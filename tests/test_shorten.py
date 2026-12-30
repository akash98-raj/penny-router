"""Long conversations: old turns are cut down, then summed up, or forgotten on request."""

import asyncio

import pytest
from conftest import BindingBackend, FakeBackend, call, say

from penny_router.backend import CallFailed
from penny_router.catalog import Usage, find
from penny_router.chat import SHORTEN_AT, SUMMARY, Chat

run = asyncio.run
BIG = Usage(SHORTEN_AT, 100)


def talk(make, tmp_path, turns, size=BIG, summary=None, words="noted"):
    """Each turn reads a file and answers. Returns (chat, backend)."""
    (tmp_path / "a.txt").write_text("SECRET-DETAIL\n", "utf-8")

    def answer(m, r):
        if r.system == SUMMARY:
            return summary or say("the user is called Ada")
        asked = r.messages[-1]["content"]
        reply = call("read_file", {"path": "a.txt"}) if isinstance(asked, str) else say(words)
        reply.usage = size
        return reply

    fake = BindingBackend(answer)
    chat = Chat(make(fake, "50"), find("opus"))

    async def go():
        for i in range(turns):
            await chat.ask(f"question {i}")

    run(go())
    return chat, fake


def test_old_turns_keep_what_was_said_but_not_the_tool_results(make, tmp_path):
    chat, fake = talk(make, tmp_path, 4)
    first, second = chat.messages[:2]
    assert first == {"role": "user", "content": "question 0"}
    assert second["content"] == "[Tools used, results removed: read_file a.txt]\nnoted"
    assert str(chat.messages).count("SECRET-DETAIL") == 3  # two turns kept, and the new one
    assert not [r for _, r in fake.sent if r.system == SUMMARY]
    roles = [m["role"] for m in chat.messages]
    assert roles == ["user", "assistant"] * (len(roles) // 2)


def test_a_small_conversation_is_left_alone(make, tmp_path):
    chat, _ = talk(make, tmp_path, 4, Usage(100, 100))
    assert str(chat.messages).count("SECRET-DETAIL") == 4


def test_very_long_old_turns_are_summed_up(make, tmp_path):
    chat, fake = talk(make, tmp_path, 4, words="x" * 70_000)
    assert "called Ada" in chat.messages[0]["content"]
    assert "x" * 70_000 not in str(chat.messages[:2])
    assert {m.tier for m, r in fake.sent if r.system == SUMMARY} == {"standard"}


def test_a_failed_summary_loses_nothing(make, tmp_path):
    for bad in (CallFailed("no", "fatal"), say("half", "max_tokens")):
        chat, _ = talk(make, tmp_path, 4, summary=bad, words="x" * 70_000)
        assert chat.messages[0]["content"] == "question 0"
        assert "x" * 70_000 in chat.messages[1]["content"]


def test_answers_of_workers_stay_readable_in_old_turns(make):
    steps = [
        call("delegate", {"tasks": [{"id": "t", "prompt": "p", "tier": "light", "kind": "find"}]}),
        say("See:\n{{t}}"),
    ]

    def answer(m, r):
        if m.tier == "light":
            return say("forty-two")
        reply = steps.pop(0) if steps else say("ok")
        reply.usage = BIG
        return reply

    chat = Chat(make(FakeBackend(answer), "50"), find("opus"))

    async def go():
        for i in range(4):
            await chat.ask(f"q{i}")

    run(go())
    assert "forty-two" in chat.messages[1]["content"]


def test_clear(make, tmp_path):
    chat, fake = talk(make, tmp_path, 2)
    chat.clear()
    run(chat.ask("new subject"))
    assert "question" not in str(fake.sent[-1][1].messages)
    assert chat.engine.ledger.spent


@pytest.mark.parametrize("change", ["model", "solo", "last note", "nothing"])
def test_thinking_is_not_sent_back_after_something_else(make, change):
    """Seen live: the API refuses thinking whose system prompt, tools or messages have changed."""
    final = []

    def answer(m, r):
        if change == "last note" and not final:
            if r.final:
                final.append(1)
                return say("ok")
            return call("list_files", {})
        return say("ok")

    fake = BindingBackend(answer)
    chat = Chat(make(fake, "50"), find("opus"))

    async def go():
        await chat.ask("one")
        await chat.ask("two")
        if change == "model":
            chat.model = find("sonnet")
        if change == "solo":
            chat.solo = True
        await chat.ask("three")
        await chat.ask("four")

    run(go())
    kept = [b for m in fake.sent[-1][1].messages if isinstance(m["content"], list)
            for b in m["content"] if b["type"] == "thinking"]  # fmt: skip
    # Only what came after the change is dropped: of 23 replies the one after the last note.
    assert len(kept) == {"model": 2, "solo": 2, "last note": 22, "nothing": 4}[change]


def test_a_conversation_can_be_shortened_again_and_again(make, monkeypatch):
    """Seen live: the second time crashed, because the old turns were plain text by then."""
    monkeypatch.setattr("penny_router.chat.SHORTEN_AT", 0)
    fake = BindingBackend(lambda m, r: say("ANSWER " + str(len(r.messages))))
    chat = Chat(make(fake, "50"), find("opus"))

    async def go():
        for n in range(8):
            await chat.ask(f"question {n}")

    run(go())
    sent = str(fake.sent[-1][1].messages)
    assert all(sent.count(f"question {n}") == 1 for n in range(8))
    assert sent.count("ANSWER") == 8
