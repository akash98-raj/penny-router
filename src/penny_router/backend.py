"""The only module that talks to the API. The SDK is slow to load, so that waits until needed."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol

from .catalog import Model, Usage

if TYPE_CHECKING:
    import anthropic

Block = dict[str, Any]


@dataclass
class Request:
    system: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] = field(default_factory=list)
    max_tokens: int = 8_000
    effort: str = "medium"
    cache: bool = False
    final: bool = False  # no more tool calls, only an answer
    may_write: bool = False  # but a final answer may still save files


@dataclass
class Reply:
    content: list[Block]
    stop_reason: str | None
    usage: Usage
    cut_by_budget: bool = False  # the output limit was lowered to fit the budget

    @property
    def text(self) -> str:
        return "".join(b["text"] for b in self.content if b["type"] == "text")


class CallFailed(Exception):
    """kind: busy (try again), model (this model cannot be used),
    size (too much text for this model), fatal (give up)."""

    def __init__(
        self, message: str, kind: str, billed: bool = False, wait: float | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.billed = billed
        self.wait = wait
        self.cost = Decimal(0)  # filled in once the budget has charged it


class Backend(Protocol):
    async def available(self) -> set[str]: ...
    async def count(self, model: Model, req: Request) -> int: ...
    async def send(
        self, model: Model, req: Request, on_text: Callable[[str], None] | None = None
    ) -> Reply: ...


def classify(e: anthropic.AnthropicError, started: bool) -> CallFailed:
    import anthropic

    if isinstance(e, anthropic.EnforcedSpendLimitReachedError):
        return CallFailed("the account's monthly spend limit is reached", "fatal", started)
    if isinstance(e, anthropic.RateLimitError):
        header = e.response.headers.get("retry-after", "")
        wait = float(header) if header.replace(".", "", 1).isdigit() else None
        return CallFailed("rate limited", "busy", started, wait)
    if isinstance(e, anthropic.AuthenticationError):
        return CallFailed("the API key was rejected", "fatal")
    if isinstance(e, anthropic.NotFoundError | anthropic.PermissionDeniedError):
        return CallFailed(f"model not usable with this key: {e.message}", "model")
    if isinstance(e, anthropic.APIStatusError):
        if "credit balance is too low" in e.message:
            return CallFailed("the API credit is used up, add some in the Claude Console", "fatal")
        if e.status_code == 400 and "retention" in e.message.lower():
            return CallFailed(f"model not usable with this account: {e.message}", "model")
        # Errors in the middle of a stream arrive under the status 200 the stream began with.
        code = e.status_code
        kind = "busy" if code < 400 or code >= 500 or code in (408, 409) else "fatal"
        return CallFailed(f"API error {e.status_code}: {e.message}", kind, started)
    # A dropped connection or timeout: the request may have run, so assume it was billed.
    if isinstance(e, anthropic.APIConnectionError):
        return CallFailed("connection failed", "busy", billed=True)
    return CallFailed(str(e), "fatal", started)


def to_reply(m: anthropic.types.Message) -> Reply:
    if m.stop_reason is None:
        raise CallFailed("the answer ended early", "busy", billed=True)
    blocks = [b.to_dict() for b in m.content]
    for b in blocks:
        b.pop("parsed_output", None)  # added by the SDK, not accepted back
    u = m.usage
    usage = Usage(
        u.input_tokens,
        u.output_tokens,
        u.cache_creation_input_tokens or 0,
        u.cache_read_input_tokens or 0,
    )
    return Reply(blocks, m.stop_reason, usage)


class AnthropicBackend:
    def __init__(self, api_key: str, **options: Any) -> None:
        import anthropic

        self._error = anthropic.AnthropicError
        # Retries are ours, so that each attempt goes through the budget.
        self._client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=0, **options)

    async def available(self) -> set[str]:
        """Model ids this key can use. Dated ids are also listed without their date."""
        ids: set[str] = set()
        try:
            async for m in self._client.models.list():
                ids.add(m.id)
                stem, _, tail = m.id.rpartition("-")
                if len(tail) == 8 and tail.isdigit():
                    ids.add(stem)
        except self._error as e:
            raise classify(e, False) from e
        return ids

    @staticmethod
    def _params(model: Model, req: Request) -> dict[str, Any]:
        p: dict[str, Any] = {"model": model.id, "system": req.system, "messages": req.messages}
        if req.tools:
            p["tools"] = req.tools
            if req.final and not req.may_write:
                p["tool_choice"] = {"type": "none"}
        if model.effort:
            p["output_config"] = {"effort": req.effort}
        if req.cache:
            p["cache_control"] = {"type": "ephemeral"}
        return p

    async def count(self, model: Model, req: Request) -> int:
        try:
            return (
                await self._client.messages.count_tokens(**self._params(model, req))
            ).input_tokens
        except self._error as e:
            failed = classify(e, False)
            failed.billed = False  # counting is free
            raise failed from e

    async def send(
        self, model: Model, req: Request, on_text: Callable[[str], None] | None = None
    ) -> Reply:
        started = False
        try:
            async with self._client.messages.stream(
                max_tokens=req.max_tokens, **self._params(model, req)
            ) as stream:
                async for event in stream:
                    started = True
                    if on_text and event.type == "text":
                        on_text(event.text)
                m = await stream.get_final_message()
        except self._error as e:
            raise classify(e, started) from e
        except Exception as e:  # a garbled reply, which the SDK reports in many ways
            raise CallFailed(f"unreadable reply: {e!r:.200}", "busy", billed=True) from e
        return to_reply(m)
