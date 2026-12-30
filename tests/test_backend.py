"""Drives the real SDK against a fake server."""

import asyncio
import json

import httpx2
import pytest
from anthropic import DefaultAsyncHttpxClient

from penny_router.backend import AnthropicBackend, CallFailed, Request
from penny_router.catalog import Usage, find

REQ = Request("sys", [{"role": "user", "content": "hi"}], [{"name": "t", "input_schema": {}}])


def sse(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


START = {
    "type": "message_start",
    "message": {
        "id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
        "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 1, "cache_creation_input_tokens": 20,
                  "cache_read_input_tokens": 30},
    },
}  # fmt: skip


def block(i, start, *deltas):
    yield {"type": "content_block_start", "index": i, "content_block": start}
    for d in deltas:
        yield {"type": "content_block_delta", "index": i, "delta": d}
    yield {"type": "content_block_stop", "index": i}


FULL = sse(
    START,
    *block(0, {"type": "thinking", "thinking": "", "signature": ""},
           {"type": "signature_delta", "signature": "sig"}),
    *block(1, {"type": "text", "text": ""}, {"type": "text_delta", "text": "Hel"},
           {"type": "text_delta", "text": "lo"}),
    *block(2, {"type": "tool_use", "id": "t1", "name": "t", "input": {}},
           {"type": "input_json_delta", "partial_json": '{"a": '},
           {"type": "input_json_delta", "partial_json": "1}"}),
    {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None},
     "usage": {"output_tokens": 42}},
    {"type": "message_stop"},
)  # fmt: skip


def backend(handler):
    client = DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
    return AnthropicBackend("test", http_client=client)


def stream(body):
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)


def test_stream_is_parsed_and_can_be_sent_back():
    seen, shown = [], []

    def handler(request):
        seen.append(json.loads(request.content))
        return stream(FULL)

    reply = asyncio.run(backend(handler).send(find("opus"), REQ, shown.append))
    assert "".join(shown) == reply.text == "Hello"
    assert reply.usage == Usage(10, 42, 20, 30)
    assert reply.stop_reason == "tool_use"
    assert reply.content == [
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "text", "text": "Hello"},
        {"type": "tool_use", "id": "t1", "name": "t", "input": {"a": 1}},
    ]
    assert seen[0]["output_config"] == {"effort": "medium"}
    assert "temperature" not in seen[0]


def test_effort_is_left_out_for_haiku_45():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json={"input_tokens": 7})

    assert asyncio.run(backend(handler).count(find("haiku-4.5"), REQ)) == 7
    assert "output_config" not in seen[0]


def error(status, kind="x", headers=None, message="m", **extra):
    body = {"type": "error", "error": {"type": kind, "message": message, **extra}}
    return lambda _: httpx2.Response(status, json=body, headers=headers)


def lost(_):
    raise httpx2.ConnectError("down")


@pytest.mark.parametrize(
    ("handler", "kind", "billed", "wait"),
    [
        (error(429, "rate_limit_error", {"retry-after": "7"}), "busy", False, 7),
        (error(429, "rate_limit_error",
               details={"error_code": "enforced_spend_limit_reached"}), "fatal", False, None),
        (error(529, "overloaded_error"), "busy", False, None),
        (error(404, "not_found_error"), "model", False, None),
        (error(403, "permission_error"), "model", False, None),
        (error(401, "authentication_error"), "fatal", False, None),
        (error(400, "invalid_request_error"), "fatal", False, None),
        (error(400, "invalid_request_error", message="data retention"), "model", False, None),
        (lost, "busy", True, None),
        (lambda _: stream(sse(START, {"type": "error", "error": {
            "type": "overloaded_error", "message": "m"}})), "busy", True, None),
    ],
)  # fmt: skip
def test_errors(handler, kind, billed, wait):
    with pytest.raises(CallFailed) as e:
        asyncio.run(backend(handler).send(find("opus"), REQ))
    assert (e.value.kind, e.value.billed, e.value.wait) == (kind, billed, wait)


class Dropped(httpx2.AsyncByteStream):
    async def __aiter__(self):
        yield sse(START).encode()
        raise httpx2.ReadError("dropped")


@pytest.mark.parametrize(
    "response",
    [
        lambda _: httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, stream=Dropped()
        ),
        lambda _: stream(sse(START, *block(0, {"type": "text", "text": "Hel"}))),
    ],
)
def test_answer_that_breaks_off_is_a_billed_failure(response):
    with pytest.raises(CallFailed) as e:
        asyncio.run(backend(response).send(find("opus"), REQ))
    assert (e.value.kind, e.value.billed) == ("busy", True)


def test_dated_ids_are_matched():
    ids = ["claude-opus-5-6", "claude-haiku-4-5-20251001"]
    data = [{"id": i, "type": "model", "display_name": i, "created_at": "2026-01-01T00:00:00Z"}
            for i in ids]  # fmt: skip
    page = {"data": data, "has_more": False, "first_id": ids[0], "last_id": ids[1]}
    found = asyncio.run(backend(lambda _: httpx2.Response(200, json=page)).available())
    assert {"claude-opus-5-6", "claude-haiku-4-5"} <= found
