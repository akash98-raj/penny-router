"""Broken replies, interruptions and other trouble must not lose answers or money."""

import asyncio
import json

import httpx2
import pytest
from conftest import FakeBackend, call, say

from penny_router import lanes as lanes_module
from penny_router.backend import AnthropicBackend, CallFailed, Reply, Request
from penny_router.catalog import MODELS, Usage, find
from penny_router.chat import Chat, Inserter
from penny_router.checks import check_json
from penny_router.engine import Task
from penny_router.lanes import Lanes

run = asyncio.run


@pytest.mark.parametrize(
    "body",
    [b"", b"event: message_start\ndata: {broken\n\n"],
)
def test_a_garbled_reply_is_a_billed_failure(body):
    def reply(_):
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
    backend = AnthropicBackend("k", http_client=client)
    with pytest.raises(CallFailed) as e:
        run(backend.send(find("haiku"), Request("s", [{"role": "user", "content": "x"}])))
    assert e.value.billed
    assert e.value.kind == "busy"


def test_deeply_nested_json_is_rejected_not_fatal():
    assert check_json("[" * 200_000, [], None)


def test_an_unexpected_error_stops_the_other_tasks(make):
    fake = FakeBackend(lambda m, r: say("x"))
    engine = make(fake, per_pool=1)

    def boom(_):
        raise RuntimeError("bug")

    with pytest.raises(RuntimeError):
        run(engine.fan_out([Task(str(i), "p") for i in range(20)], "cheap", done=boom))
    assert len(fake.sent) < 5
    assert engine.ledger.held == 0


def test_a_rest_that_ends_between_two_clock_readings_does_not_hang(monkeypatch):
    lanes = Lanes({m.id for m in MODELS})
    clock = iter([0.0, 0.9, 1.1, 1.2, 1.3, 1.4, 1.5])

    async def go():
        await lanes.rest(find("haiku"), 1.0)
        return await asyncio.wait_for(lanes.acquire("light", "cheap"), 3)

    class Time:
        monotonic = staticmethod(lambda: next(clock))

    monkeypatch.setattr(lanes_module, "time", Time)
    assert run(go()) == find("haiku")


def test_an_empty_reply_is_not_sent_back_empty(make):
    replies = iter([Reply([], "end_turn", Usage(10, 0)), say("fine")])
    chat = Chat(make(FakeBackend(lambda m, r: next(replies))), find("opus"))
    run(chat.ask("a"))
    assert run(chat.ask("b")) == "fine"
    assert all(m["content"] for m in chat.messages)


def test_redo_in_all_mode_does_not_fall_back_to_a_weaker_model(make):
    engine = make(FakeBackend(lambda m, r: say("x")))
    for _ in range(20):
        r = run(engine.work(Task("a", "p", "strong", level=1), "all"))
        assert r.tried[0].tier == "strong"


def test_cost_of_a_lost_call_is_not_put_on_the_model_that_answered(make):
    failures = iter([CallFailed("gone", "model", billed=True)])
    engine = make(FakeBackend(lambda m, r: next(failures, None) or say("x")))
    r = run(engine.work(Task("a", "p"), "auto"))
    (row,) = engine.learner.history.rows()
    assert row.cost < float(r.cost)
    assert r.cost == engine.ledger.spent


@pytest.mark.parametrize(
    ("pieces", "want"),
    [
        (["{{nope}} {", "{t}}"], "{{nope}} ANS"),
        (["{{open}}", "t}}"], "has {{t}}"),  # inserted text is not searched for markers
        (list("a {{t}} {x} {{{t}} {{ t }} {"), "a ANS {x} {ANS ANS {"),
        (["{{t}", "}"], "ANS"),
        (["{{t\n", "}}"], "{{t\n}}"),
    ],
)
def test_inserter(pieces, want):
    i = Inserter({"t": "ANS", "open": "has {{"})
    assert "".join(map(i.feed, pieces)) + i.flush() == want


def test_same_id_in_two_calls_of_one_reply_is_refused(make):
    def args(prompt):
        return {"tasks": [{"id": "t", "prompt": prompt, "tier": "light", "kind": "find"}]}

    two = call("delegate", args("one"))
    other = call("delegate", args("two")).content[0]
    two.content.append({**other, "id": "second"})
    script = iter([two, say("{{t}}")])
    fake = FakeBackend(
        lambda m, r: next(script) if m.alias == "opus" else say(r.messages[0]["content"])
    )
    chat = Chat(make(fake), find("opus"))
    assert run(chat.ask("go")) == "one"
    first, second = chat.messages[2]["content"]
    assert json.loads(first["content"])[0]["ok"]
    assert second["is_error"]


def test_restarted_answer_is_announced(make):
    class Drops(FakeBackend):
        async def send(self, model, req, on_text=None):
            if not self.sent:
                on_text("Hello {{t")
                self.sent.append((model, req))
                raise CallFailed("dropped", "busy", billed=True, wait=0)
            on_text("Hello world")
            return say("Hello world")

    shown = []
    chat = Chat(make(Drops(lambda m, r: say(""))), find("opus"), on_text=shown.append)
    assert run(chat.ask("go")) == "Hello world"
    assert "starting the answer again]\nHello world" in "".join(shown)


def test_a_locked_history_does_not_lose_the_answer(make):
    engine = make(FakeBackend(lambda m, r: say("x")))
    engine.learner.history.close()
    r = run(engine.work(Task("a", "p"), "auto"))
    assert r.ok
