"""Sends worker calls through the Message Batches API: half price, but the answer takes a while."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from itertools import count
from typing import Any

from .backend import AnthropicBackend, CallFailed, Reply, Request, classify, to_reply
from .catalog import Model

MAX_REQUESTS = 100_000
MAX_BYTES = 200_000_000  # the API takes 256 MB; this leaves room for what wraps the requests
GIVE_UP = 25 * 3600.0  # a batch ends within 24 hours
MAX_PAUSE = 300.0
CANCEL_TIMEOUT = 5.0  # Ctrl+C must not hang


def _retrieved(f: asyncio.Future) -> None:
    """Marks an error as seen, in case its waiter is cancelled before it can look."""
    if not f.cancelled():
        f.exception()


class _Batch:
    def __init__(self) -> None:
        self.entries: dict[str, dict[str, Any]] = {}
        self.waiting: dict[str, asyncio.Future[Reply]] = {}
        self.size = 0
        self.full = asyncio.Event()
        self.task: asyncio.Task[None]
        self.creating: asyncio.Task[Any] | None = None
        self.ended = False

    def fail(self, message: str, kind: str, billed: bool, wait: float | None = None) -> None:
        # One exception each, because the budget writes the cost of its call on it.
        for f in self.waiting.values():
            if not f.done():
                f.set_exception(CallFailed(message, kind, billed, wait))


def _outcome(result: Any) -> Reply | CallFailed:
    if result.type == "succeeded":
        try:
            reply = to_reply(result.message)
        except CallFailed as e:
            return e
        except Exception as e:
            return CallFailed(f"unreadable reply: {e!r:.200}", "busy", billed=True)
        return replace(reply, usage=replace(reply.usage, batch=True))
    if result.type != "errored":
        why = "the batch expired" if result.type == "expired" else "the batch was cancelled"
        return CallFailed(f"{why} before this request ran", "busy")
    error = result.error.error
    # The same kinds as `classify` gives for these errors outside a batch.
    kind = "busy"
    details = getattr(error, "details", None) or {}
    if error.type in ("authentication_error", "billing_error"):
        kind = "fatal"
    elif error.type in ("not_found_error", "permission_error"):
        kind = "model"
    elif error.type == "invalid_request_error":
        kind = "model" if "retention" in error.message.lower() else "fatal"
    elif details.get("error_code") == "enforced_spend_limit_reached":
        kind = "fatal"
    return CallFailed(f"API error in batch ({error.type}): {error.message}", kind)


class BatchBackend:
    """Calls that stream go to `inner` directly. The others are collected for `gather` seconds
    and sent as one batch."""

    def __init__(
        self,
        inner: AnthropicBackend,
        gather: float = 2.0,
        poll: float = 20.0,
        log: Callable[[str], None] = lambda text: None,
    ) -> None:
        self.inner = inner
        self.gather = gather
        self.poll = poll
        self.log = log
        self._queued: _Batch | None = None
        self._ids = count()

    async def available(self) -> set[str]:
        return await self.inner.available()

    async def count(self, model: Model, req: Request) -> int:
        return await self.inner.count(model, req)

    async def send(
        self, model: Model, req: Request, on_text: Callable[[str], None] | None = None
    ) -> Reply:
        if on_text is not None:
            return await self.inner.send(model, req, on_text)
        key = f"req-{next(self._ids)}"
        params = {**self.inner._params(model, req), "max_tokens": req.max_tokens}
        entry = {"custom_id": key, "params": params}
        size = len(json.dumps(entry))
        batch = self._queued
        if batch and (len(batch.entries) >= MAX_REQUESTS or batch.size + size > MAX_BYTES):
            batch.full.set()
            batch = None
        if not batch:
            batch = self._queued = _Batch()
            batch.task = asyncio.create_task(self._run(batch))
        future: asyncio.Future[Reply] = asyncio.get_running_loop().create_future()
        future.add_done_callback(_retrieved)
        batch.entries[key], batch.waiting[key] = entry, future
        batch.size += size
        try:
            return await future
        except asyncio.CancelledError:
            del batch.waiting[key]
            batch.entries.pop(key)  # if not yet submitted, it is never paid for
            if not batch.waiting:
                await self._abandon(batch)
            raise

    async def _run(self, batch: _Batch) -> None:
        try:
            with suppress(TimeoutError):
                await asyncio.wait_for(batch.full.wait(), self.gather)
            if self._queued is batch:
                self._queued = None
            await self._submit(batch)
        finally:  # no waiter may be left hanging, whatever went wrong
            batch.fail("the batch was lost track of", "busy", bool(batch.creating))

    async def _submit(self, batch: _Batch) -> None:
        api = self.inner._client.messages.batches
        requests = list(batch.entries.values())
        batch.creating = asyncio.create_task(api.create(requests=requests))
        batch.creating.add_done_callback(_retrieved)
        try:
            # Shielded: a batch whose id never arrived could not be cancelled.
            batch_id = (await asyncio.shield(batch.creating)).id
        except self.inner._error as error:
            e = classify(error, False)
            batch.fail(str(e), e.kind, e.billed, e.wait)
            return
        self.log(f"batch of {len(requests)} submitted: {batch_id}")
        await self._collect(batch, batch_id)

    async def _collect(self, batch: _Batch, batch_id: str) -> None:
        import anthropic

        api = self.inner._client.messages.batches
        deadline = time.monotonic() + GIVE_UP
        pause = self.poll
        # The batch is being paid for, so most failures here only mean: ask again later.
        while True:
            await asyncio.sleep(pause)
            try:
                if not batch.ended:
                    status = (await api.retrieve(batch_id)).processing_status
                    batch.ended = status == "ended"
                    if batch.ended:
                        self.log(f"batch ended: {batch_id}")
                if batch.ended:
                    async for item in await api.results(batch_id):
                        future = batch.waiting.get(item.custom_id)
                        if future and not future.done():
                            out = _outcome(item.result)
                            if isinstance(out, Reply):
                                future.set_result(out)
                            else:
                                future.set_exception(out)
                    break
                pause = self.poll
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
                message = f"batch {batch_id}: {classify(error, False)}"
                self.log(message)
                batch.fail(message, "fatal", True)
                return
            except Exception:
                pause = min(pause * 2, max(self.poll, MAX_PAUSE))
            if time.monotonic() > deadline:
                message = f"batch {batch_id}: no result after {GIVE_UP / 3600:.0f} hours"
                self.log(message)
                batch.fail(message, "busy", True)
                return
        batch.fail("the batch had no result for this request", "busy", True)

    async def _abandon(self, batch: _Batch) -> None:
        """Nobody waits for this batch any more, so stop paying for it."""
        if self._queued is batch:
            self._queued = None
        batch.task.cancel()
        if batch.creating and not batch.ended:
            try:
                async with asyncio.timeout(CANCEL_TIMEOUT):
                    batch_id = (await asyncio.shield(batch.creating)).id
                    await self.inner._client.messages.batches.cancel(batch_id)
                self.log(f"batch cancelled: {batch_id}")
            except Exception as e:
                self.log(f"a batch could not be cancelled and may still be billed: {e!r:.200}")
        await asyncio.wait([batch.task])
