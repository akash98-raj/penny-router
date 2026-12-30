"""The Batches backend against a fake client."""

import asyncio
import gc
import json
from decimal import Decimal
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest
from anthropic.types.messages import MessageBatchIndividualResponse

from penny_router import batch as batching
from penny_router.backend import AnthropicBackend, CallFailed, Request
from penny_router.batch import BatchBackend
from penny_router.budget import Ledger
from penny_router.catalog import Usage, find
from penny_router.engine import Engine, Task
from penny_router.files import Files
from penny_router.lanes import Lanes
from tests.conftest import FakeBackend

OPUS = find("opus")


def message(text="ok", stop="end_turn"):
    return {
        "id": "m", "type": "message", "role": "assistant", "model": "x",
        "content": [{"type": "text", "text": text}], "stop_reason": stop, "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 50},
    }  # fmt: skip


def succeeded(request):
    return {"type": "succeeded", "message": message(request["params"]["messages"][0]["content"])}


def errored(kind, text="m", **extra):
    error = {"type": kind, "message": text, **extra}
    return {"type": "errored", "error": {"type": "error", "error": error}}


def status(code):
    request = httpx2.Request("GET", "http://x")
    cls = {401: anthropic.AuthenticationError, 500: anthropic.InternalServerError}[code]
    return cls("m", response=httpx2.Response(code, request=request), body=None)


def dropped():
    return anthropic.APIConnectionError(request=httpx2.Request("GET", "http://x"))


class FakeBatches:
    """`answer(request)` returns the result of one request, or None to leave it out."""

    def __init__(self, answer=succeeded, polls=0, fail=None):
        self.answer, self.polls = answer, polls
        self.fail = fail or {}  # method name -> exceptions to raise, in turn
        self.batches, self.cancelled = {}, []
        self.retrieved = 0
        self.wait = None

    def _maybe_fail(self, name):
        if self.fail.get(name):
            raise self.fail[name].pop(0)

    async def create(self, requests):
        if self.wait:
            await self.wait.wait()
        self._maybe_fail("create")
        key = f"batch_{len(self.batches)}"
        self.batches[key] = json.loads(json.dumps(requests))
        return NS(id=key)

    async def retrieve(self, key):
        self._maybe_fail("retrieve")
        self.retrieved += 1
        done = self.retrieved > self.polls
        return NS(processing_status="ended" if done else "in_progress")

    async def results(self, key):
        self._maybe_fail("results")

        async def rows():
            for r in reversed(self.batches[key]):
                if result := self.answer(r):
                    yield MessageBatchIndividualResponse.model_validate(
                        {"custom_id": r["custom_id"], "result": result}
                    )

        return rows()

    async def cancel(self, key):
        self.cancelled.append(key)


class Inner(FakeBackend):
    """FakeBackend with what BatchBackend needs of an AnthropicBackend."""

    _params = staticmethod(AnthropicBackend._params)
    _error = anthropic.AnthropicError

    def __init__(self, batches):
        super().__init__()
        self._client = NS(messages=NS(batches=batches))


def make(batches=None, **options):
    batches = batches or FakeBatches()
    logs = []
    options = {"gather": 0.01, "poll": 0, "log": logs.append, **options}
    return BatchBackend(Inner(batches), **options), batches, logs


def req(text="hi", **options):
    return Request("sys", [{"role": "user", "content": text}], **options)


async def gather(backend, *texts):
    sends = (backend.send(OPUS, req(t)) for t in texts)
    return await asyncio.gather(*sends, return_exceptions=True)


def test_one_batch_out_of_order():
    backend, batches, logs = make()
    replies = asyncio.run(gather(backend, "a", "b", "c"))
    assert [r.text for r in replies] == ["a", "b", "c"]
    assert all(r.usage == Usage(100, 50, batch=True) for r in replies)
    [sent] = batches.batches.values()
    assert len({r["custom_id"] for r in sent}) == 3
    assert sent[0]["params"]["max_tokens"] == 8_000
    assert "stream" not in sent[0]["params"]
    assert logs == ["batch of 3 submitted: batch_0", "batch ended: batch_0"]


def test_late_requests_start_a_new_batch():
    backend, batches, _ = make()

    async def main():
        first = asyncio.create_task(backend.send(OPUS, req("a")))
        await asyncio.sleep(0.05)
        return await backend.send(OPUS, req("b")), await first

    b, a = asyncio.run(main())
    assert (a.text, b.text, len(batches.batches)) == ("a", "b", 2)


@pytest.mark.parametrize(("name", "value"), [("MAX_REQUESTS", 2), ("MAX_BYTES", 400)])
def test_split_at_the_limits(monkeypatch, name, value):
    monkeypatch.setattr(batching, name, value)
    backend, batches, _ = make()
    replies = asyncio.run(gather(backend, "a", "b", "c"))
    assert [r.text for r in replies] == ["a", "b", "c"]
    sizes = [len(b) for b in batches.batches.values()]
    assert sum(sizes) == 3 and len(sizes) > 1


def test_batch_usage_costs_half_in_the_ledger():
    backend, _, _ = make()

    async def main():
        ledger = Ledger(Decimal(1))
        hold = await ledger.reserve(OPUS, 100, 1_000)
        reply = await backend.send(OPUS, req())
        return await ledger.settle(hold, "worker", reply.usage), ledger

    cost, ledger = asyncio.run(main())
    assert cost == ledger.spent == OPUS.cost(Usage(100, 50)) / 2
    assert ledger.lines["worker", OPUS.id].usage == Usage(100, 50)


@pytest.mark.parametrize(
    ("result", "kind", "billed"),
    [
        (errored("invalid_request_error"), "fatal", False),
        (errored("invalid_request_error", "data retention"), "model", False),
        (errored("not_found_error"), "model", False),
        (errored("permission_error"), "model", False),
        (errored("authentication_error"), "fatal", False),
        (errored("overloaded_error"), "busy", False),
        (errored("api_error"), "busy", False),
        (errored("rate_limit_error",
                 details={"error_code": "enforced_spend_limit_reached"}), "fatal", False),
        ({"type": "expired"}, "busy", False),
        ({"type": "canceled"}, "busy", False),
        ({"type": "succeeded", "message": message(stop=None)}, "busy", True),
        (None, "busy", True),
    ],
)  # fmt: skip
def test_failed_results(result, kind, billed):
    backend, _, _ = make(FakeBatches(lambda _: result))
    [e] = asyncio.run(gather(backend, "a"))
    assert isinstance(e, CallFailed)
    assert (e.kind, e.billed) == (kind, billed)


def test_streaming_call_is_not_batched():
    backend, batches, _ = make()
    reply = asyncio.run(backend.send(OPUS, req(), on_text=lambda _: None))
    assert reply.text == "ok" and not reply.usage.batch
    assert not batches.batches and len(backend.inner.sent) == 1


@pytest.mark.parametrize(
    ("error", "kind", "billed"),
    [(status(500), "busy", False), (status(401), "fatal", False), (dropped(), "busy", True)],
)
def test_create_failure(error, kind, billed):
    backend, _, _ = make(FakeBatches(fail={"create": [error]}))
    first, second = asyncio.run(gather(backend, "a", "b"))
    assert first is not second
    for e in (first, second):
        assert (e.kind, e.billed) == (kind, billed)


def test_polling_survives_transient_failures():
    fail = {"retrieve": [dropped(), status(500)], "results": [httpx2.ReadError("cut")]}
    backend, batches, logs = make(FakeBatches(polls=2, fail=fail))
    [reply] = asyncio.run(gather(backend, "a"))
    assert reply.text == "a"
    assert batches.retrieved == 3 and len(logs) == 2


def test_rejected_key_while_polling_gives_up():
    backend, _, _ = make(FakeBatches(fail={"retrieve": [status(401)]}))
    [e] = asyncio.run(gather(backend, "a"))
    assert (e.kind, e.billed) == ("fatal", True)


def test_gives_up_in_the_end(monkeypatch):
    monkeypatch.setattr(batching, "GIVE_UP", 0.02)
    backend, _, _ = make(FakeBatches(polls=10**9))
    [e] = asyncio.run(gather(backend, "a"))
    assert (e.kind, e.billed) == ("busy", True)


async def start(backend, *texts, wait=0.05):
    tasks = [asyncio.create_task(backend.send(OPUS, req(t))) for t in texts]
    await asyncio.sleep(wait)
    return tasks


def test_cancelling_one_waiter_leaves_the_others():
    backend, batches, _ = make(FakeBatches(polls=20), poll=0.005)

    async def main():
        a, b = await start(backend, "a", "b")
        a.cancel()
        return await b

    assert asyncio.run(main()).text == "b"
    assert not batches.cancelled


def test_cancelled_before_submission_is_not_sent():
    backend, batches, _ = make(gather=0.05)

    async def main():
        a, b = await start(backend, "a", "b", wait=0)
        a.cancel()
        return await b

    asyncio.run(main())
    [sent] = batches.batches.values()
    assert len(sent) == 1


def test_cancelling_all_waiters_cancels_the_batch():
    backend, batches, logs = make(FakeBatches(polls=10**9), poll=0.005)

    async def main():
        tasks = await start(backend, "a", "b")
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        assert batches.cancelled == ["batch_0"]
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(main())
    assert logs[-1] == "batch cancelled: batch_0"


def test_cancel_while_submitting_still_cancels_the_batch():
    batches = FakeBatches(polls=10**9)
    backend, _, _ = make(batches)

    async def main():
        batches.wait = asyncio.Event()
        [task] = await start(backend, "a")
        task.cancel()
        await asyncio.sleep(0.01)
        batches.wait.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert batches.cancelled == ["batch_0"]


def test_cancel_before_submission_sends_nothing():
    backend, batches, _ = make(gather=10)

    async def main():
        [task] = await start(backend, "a", wait=0)
        task.cancel()
        await asyncio.wait([task])
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(main())
    assert not batches.batches


def test_loop_shutting_down_cancels_the_batch(caplog):
    backend, batches, _ = make(FakeBatches(polls=10**9), poll=0.005)

    async def main():
        await start(backend, "a", "b")

    asyncio.run(main())
    gc.collect()
    assert batches.cancelled == ["batch_0"]
    assert "never retrieved" not in caplog.text


def test_fan_out_through_the_engine(tmp_path):
    backend, batches, _ = make(gather=0.05)
    ledger = Ledger(Decimal(10))
    engine = Engine(backend, ledger, Lanes(), Files(tmp_path))
    tasks = [Task(str(i), f"task {i}") for i in range(3)]
    results = asyncio.run(engine.fan_out(tasks, "cheap"))
    assert all(r.ok for r in results)
    assert [r.text.split()[-1] for r in results] == ["0", "1", "2"]
    assert len(batches.batches) == 1
    haiku = find("haiku")
    assert ledger.spent == 3 * haiku.cost(Usage(100, 50)) / 2
