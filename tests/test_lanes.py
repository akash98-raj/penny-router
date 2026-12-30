import asyncio
from collections import Counter

import pytest
from conftest import FakeBackend, call, say

from penny_router.backend import CallFailed
from penny_router.catalog import MODELS, find
from penny_router.engine import WORKER_TURNS, Task

run = asyncio.run


def tasks(n, tier="standard"):
    return [Task(str(i), "p", tier) for i in range(n)]


def used(fake):
    return Counter(m.alias for m, _ in fake.sent)


def test_cheap_uses_one_model_and_queues(make):
    fake = FakeBackend(seconds=0.01)
    results = run(make(fake).fan_out(tasks(20), "cheap"))
    assert all(r.ok for r in results)
    assert set(used(fake)) == {"sonnet"}
    assert fake.peak["all"] == 5


def test_auto_overflows_to_older_models(make):
    fake = FakeBackend(seconds=0.01)
    results = run(make(fake).fan_out(tasks(20), "auto"))
    assert all(r.ok for r in results)
    # 5.6 and 5.5 share a rate limit, so the overflow goes to 5 and then 4.6
    assert set(used(fake)) == {"sonnet", "sonnet-5", "sonnet-4.6"}
    assert fake.peak["all"] == 15
    assert max(fake.peak[p] for p in ("sonnet-5.5+", "sonnet-5", "sonnet-4.6")) == 5


def test_auto_does_not_overflow_to_a_much_dearer_model(make):
    fake = FakeBackend(seconds=0.005)
    run(make(fake).fan_out(tasks(20, "light"), "auto"))
    assert set(used(fake)) == {"haiku"}


def test_auto_uses_the_dearer_model_when_the_cheap_one_is_rate_limited(make):
    limited = CallFailed("rate limited", "busy", wait=30)
    fake = FakeBackend(lambda m, r: limited if m.alias == "haiku" else say("ok"))
    results = run(make(fake).fan_out(tasks(3, "light"), "auto"))
    assert [r.model for r in results] == ["haiku-4.5"] * 3


def test_all_reaches_every_model_evenly(make):
    fake = FakeBackend(seconds=0.002)
    results = run(make(fake).fan_out(tasks(2 * len(MODELS)), "all"))
    assert all(r.ok for r in results)
    assert used(fake) == {m.alias: 2 for m in MODELS}


def test_unusable_model_is_dropped_and_replaced(make):
    fake = FakeBackend(lambda m, r: CallFailed("404", "model") if m.alias == "sonnet" else say("k"))
    engine = make(fake)
    results = run(engine.fan_out(tasks(1), "cheap"))
    assert (results[0].ok, results[0].model) == (True, "sonnet-5.5")
    assert find("sonnet") not in engine.lanes.models


def test_pinned_model_is_respected(make):
    fake = FakeBackend()
    r = run(make(fake).work(Task("a", "p", "light", find("opus-4.6")), "auto"))
    assert r.model == "opus-4.6"


def test_retries_then_gives_up_without_charging(make):
    fake = FakeBackend(lambda m, r: CallFailed("busy", "busy", wait=0.001))
    engine = make(fake)
    r = run(engine.work(Task("a", "p", model=find("haiku")), "auto"))
    assert (r.ok, len(fake.sent), engine.ledger.spent) == (False, 5, 0)


def test_dropped_connection_is_charged(make):
    replies = iter([CallFailed("lost", "busy", billed=True, wait=0.001), say("ok")])
    engine = make(FakeBackend(lambda m, r: next(replies)))
    r = run(engine.work(Task("a", "p"), "cheap"))
    assert r.ok
    assert r.cost == engine.ledger.spent
    line = engine.ledger.lines["worker", "claude-haiku-5-5"]
    assert (line.calls, line.unknown) == (2, 1)
    assert engine.ledger.held == 0


def test_cancelled_call_is_charged_and_frees_its_lane(make):
    engine = make(FakeBackend(seconds=10))

    async def go():
        t = asyncio.create_task(engine.work(Task("a", "p"), "cheap"))
        await asyncio.sleep(0.02)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t

    run(go())
    assert engine.ledger.spent > 0
    assert engine.ledger.held == 0
    assert sum(engine.lanes.running.values()) == 0


@pytest.mark.parametrize("reply", [say("", "refusal"), say("half", "max_tokens"), say("")])
def test_bad_endings_are_failures(make, reply):
    assert not run(make(FakeBackend(lambda m, r: reply)).work(Task("a", "p"), "cheap")).ok


def test_unreadable_attachment_is_a_failed_task(make, monkeypatch):
    engine = make()

    def denied(**_):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(engine.files, "read_file", denied)
    r = run(engine.work(Task("a", "p", files=["x"]), "cheap"))
    assert not r.ok
    assert "Permission denied" in r.text


def test_worker_that_never_finishes_is_stopped(make):
    fake = FakeBackend(lambda m, r: call("list_files", {}))
    r = run(make(fake).work(Task("a", "p", model=find("haiku")), "cheap"))
    assert not r.ok
    assert len(fake.sent) == WORKER_TURNS
