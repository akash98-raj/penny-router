import asyncio
import hashlib
import json
from collections import Counter
from decimal import Decimal

import pytest

from penny_router.backend import CallFailed, Reply
from penny_router.budget import Ledger
from penny_router.catalog import Usage
from penny_router.engine import Engine
from penny_router.files import Files
from penny_router.lanes import Lanes


def say(text, stop="end_turn", usage=None):
    return Reply([{"type": "text", "text": text}], stop, usage or Usage(100, 50))


def call(name, args, stop="tool_use", id="t1"):
    block = {"type": "tool_use", "id": id, "name": name, "input": args}
    return Reply([block], stop, Usage(100, 50))


class FakeBackend:
    """`answer(model, request)` returns a Reply or an exception to raise.

    tokens=0 counts the request's real size instead of a fixed number.
    """

    def __init__(self, answer=lambda m, r: say("ok"), tokens=100, seconds=0.0):
        self.answer, self.tokens, self.seconds = answer, tokens, seconds
        self.sent = []
        self.now, self.peak = Counter(), Counter()

    async def available(self):
        return set()

    async def count(self, model, req):
        return self.tokens or len(json.dumps(req.messages)) // 3

    async def send(self, model, req, on_text=None):
        assert req.effort in ("low", "medium", "high"), f"invalid effort {req.effort!r}"
        assert all(m["content"] for m in req.messages), "empty message"
        self.sent.append((model, req))
        for key in (model.pool, "all"):
            self.now[key] += 1
            self.peak[key] = max(self.peak[key], self.now[key])
        try:
            await asyncio.sleep(self.seconds)
        finally:
            self.now[model.pool] -= 1
            self.now["all"] -= 1
        out = self.answer(model, req)
        if isinstance(out, Exception):
            raise out
        return out


@pytest.fixture
def make(tmp_path):
    def _make(backend=None, cap="10", per_pool=5):
        return Engine(
            backend or FakeBackend(),
            Ledger(Decimal(cap)),
            Lanes(per_pool=per_pool),
            Files(tmp_path),
            backoff=0.01,
        )

    return _make


class BindingBackend(FakeBackend):
    """Like the API with current models: every reply starts with a thinking block that is only
    valid after exactly the system prompt, tools and messages it was produced after."""

    @staticmethod
    def _signature(req, before):
        said = [
            (
                m["role"],
                [b for b in m["content"] if b["type"] != "thinking"]
                if isinstance(m["content"], list)
                else [{"type": "text", "text": m["content"]}],
            )
            for m in before
        ]
        return hashlib.sha256(json.dumps([req.system, req.tools, said]).encode()).hexdigest()

    async def send(self, model, req, on_text=None):
        for i, m in enumerate(req.messages):
            for b in m["content"] if isinstance(m["content"], list) else ():
                if b["type"] == "thinking" and b["signature"] != self._signature(
                    req, req.messages[:i]
                ):
                    raise CallFailed(f"thinking in message {i} is bound elsewhere", "fatal")
        reply = await super().send(model, req, on_text)
        block = {
            "type": "thinking",
            "thinking": "",
            "signature": self._signature(req, req.messages),
        }
        reply.content = [block, *reply.content]
        return reply
