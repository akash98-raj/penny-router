"""Long attached files, caching, and turns that are taken back or cancelled."""

import asyncio
import json
import threading

import pytest
from conftest import FakeBackend, call, say

from penny_router.backend import CallFailed
from penny_router.budget import BudgetExceeded
from penny_router.catalog import find
from penny_router.changes import YES, Changes
from penny_router.chat import LAST, Chat
from penny_router.engine import ATTACH_CHARS, WORKER_SYSTEM, Task

run = asyncio.run
NOTE = "these files had already been changed: "


def numbered(tmp_path, name, count, width=0):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"row{i}{'x' * width}\n" for i in range(1, count + 1)), "utf-8")


def delegate(**extra):
    task = {"id": "g", "prompt": "Count.", "tier": "light", "kind": "find", **extra}
    return call("delegate", {"tasks": [task]})


def writing(make, script, approve=lambda _: YES, worker=lambda m, r: say("done")):
    """The coordinator follows the script, in which an exception is a failed call."""
    steps = iter(script)
    fake = FakeBackend(lambda m, r: worker(m, r) if r.system == WORKER_SYSTEM else next(steps))
    engine = make(fake)
    changes = Changes(engine.files, engine.learner, approve)
    return fake, Chat(engine, find("opus"), changes=changes)


def write(path, content="new", id="t1"):
    return call("write_file", {"path": path, "content": content}, id=id)


def failed():
    return CallFailed("no", "fatal")


def test_a_long_file_is_attached_whole(make, tmp_path):
    numbered(tmp_path, "big.log", 4_000)
    fake = FakeBackend(lambda m, r: say("4000"))
    r = run(make(fake).work(Task("a", "p", files=["big.log"]), "cheap"))
    prompt = fake.sent[0][1].messages[0]["content"]
    assert "big.log: lines 1-4000 of 4000\n1\trow1\n" in prompt
    assert prompt.endswith("\n4000\trow4000\n</file>")
    assert r.note == ""


def test_a_file_above_the_limit_is_announced(make, tmp_path):
    numbered(tmp_path, "big.log", 9_000, 40)
    fake = FakeBackend(lambda m, r: say("x"))
    r = run(make(fake).work(Task("a", "p", files=["big.log"]), "cheap"))
    prompt = fake.sent[0][1].messages[0]["content"]
    body = prompt.split("of 9000\n")[1].split("\n</file>")[0]
    last = int(body.rsplit("\n", 1)[1].split("\t")[0])
    assert len(body) <= ATTACH_CHARS
    assert len(f"{body}\n{last + 1}\trow{last + 1}{'x' * 40}") > ATTACH_CHARS
    assert body.endswith(f"row{last}{'x' * 40}")
    remark = prompt.split("</file>")[1]
    assert f"only lines 1-{last} of 9000" in remark
    assert f"read_file from start={last + 1}." in remark
    assert "must say so" in remark
    assert r.note == f"big.log: only lines 1-{last} of 9000 was read"


@pytest.mark.parametrize("rows", [1, 3])
def test_a_first_line_above_the_limit_is_cut(make, tmp_path, rows):
    (tmp_path / "one.txt").write_text("\n".join(["y" * (ATTACH_CHARS + 10)] * rows), "utf-8")
    fake = FakeBackend(lambda m, r: say("x"))
    r = run(make(fake).work(Task("a", "p", files=["one.txt"]), "cheap"))
    prompt = fake.sent[0][1].messages[0]["content"]
    assert f"only the beginning of line 1 of {rows}" in prompt
    assert len(prompt) < ATTACH_CHARS + 1_000
    assert "the beginning of line 1" in r.note


def test_a_read_error_is_a_failed_task(make, monkeypatch):
    engine = make()

    def denied(_):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(engine.files, "lines", denied)
    r = run(engine.work(Task("a", "p", files=["x"]), "cheap"))
    assert not r.ok
    assert "Permission denied" in r.text


@pytest.mark.parametrize("reply", [say("", "refusal"), CallFailed("no", "fatal")])
def test_the_note_is_kept_when_the_task_fails(make, tmp_path, reply):
    numbered(tmp_path, "big.log", 9_000, 40)
    fake = FakeBackend(lambda m, r: reply)
    r = run(make(fake).work(Task("a", "p", files=["big.log"]), "cheap"))
    assert not r.ok
    assert "big.log: only lines" in r.note


@pytest.mark.parametrize("save", [False, True])
def test_the_coordinator_is_told_about_a_cut_file(make, tmp_path, save):
    numbered(tmp_path, "big.log", 9_000, 40)
    extra = {"save_to": "out.txt"} if save else {}
    _, chat = writing(make, [delegate(files=["big.log"], **extra), say("ok")])
    run(chat.ask("go"))
    (report,) = json.loads(chat.messages[2]["content"][0]["content"])
    assert "big.log: only lines" in report["note"]
    assert report["check"] == "partial"
    assert ("file" in report) is save


def test_each_lists_the_incomplete_files(make, tmp_path):
    numbered(tmp_path, "in/big.log", 9_000, 40)
    numbered(tmp_path, "in/small.log", 3)
    _, chat = writing(make, [delegate(each="in/*.log"), say("ok")])
    run(chat.ask("go"))
    (report,) = json.loads(chat.messages[2]["content"][0]["content"])
    assert "{{g}}" in report["note"]
    assert list(report["incomplete"]) == ["in/big.log"]
    assert "in/big.log: only lines" in report["incomplete"]["in/big.log"]


@pytest.mark.parametrize(
    ("files", "count", "first"), [([], 0, True), (["a"], 3, False), (["a"], 9_000, True)]
)
def test_the_first_call_is_cached_only_if_tool_calls_are_likely(
    make, tmp_path, files, count, first
):
    numbered(tmp_path, "a", count, 40)
    replies = iter([call("list_files", {}), call("list_files", {}), say("x")])
    fake = FakeBackend(lambda m, r: next(replies))
    run(make(fake).work(Task("a", "p", files=files), "cheap"))
    assert [r.cache for _, r in fake.sent] == [first, True, True]


def test_changes_of_failed_turns_are_told_until_a_turn_succeeds(make, tmp_path):
    (tmp_path / "same.txt").write_text("new", "utf-8")
    (tmp_path / "e.txt").write_text("old", "utf-8")
    edit = call("edit_file", {"path": "e.txt", "old": "old", "new": "new"})
    script = [write("./a.txt"), write("same.txt"), failed(), write("b.txt"), edit, failed()]
    _, chat = writing(make, [*script, say("ok"), say("ok")])
    for text in ("one", "two"):
        with pytest.raises(CallFailed):
            run(chat.ask(text))
    assert chat.messages == []
    run(chat.ask("three"))
    assert chat.messages[0]["content"].endswith(f"{NOTE}a.txt, b.txt, e.txt]")
    run(chat.ask("four"))
    assert chat.messages[-2]["content"] == "four"


def test_changes_are_told_after_a_refusal(make):
    script = [delegate(save_to="s.txt"), say("", "refusal"), say("ok")]
    _, chat = writing(make, script)
    run(chat.ask("one"))
    assert chat.messages == []
    run(chat.ask("two"))
    assert chat.messages[0]["content"].endswith(f"{NOTE}s.txt]")


def test_the_last_note_does_not_stay_after_the_turn(make):
    sent = []

    def answer(m, r):
        sent.append(r.messages[-1]["content"])
        return say("ok") if r.final else call("search", {"text": "x"})

    chat = Chat(make(FakeBackend(answer)), find("opus"), solo=True)
    chat._fit = lambda size, results: True
    run(chat.ask("go"))
    assert sent[-1][-1]["text"] == LAST
    assert LAST not in str(chat.messages)
    assert [b["type"] for b in chat.messages[2]["content"]] == ["tool_result"]


def test_a_plain_message_gets_its_text_form_back(make):
    engine = make(FakeBackend(lambda m, r: say("ok")))
    chat = Chat(engine, find("opus"))
    real = engine.direct

    async def direct(model, req, *args, **kwargs):
        if not req.final:
            raise BudgetExceeded("no room")
        return await real(model, req, *args, **kwargs)

    engine.direct = direct
    run(chat.ask("go"))
    assert chat.messages[0]["content"] == "go"


@pytest.mark.parametrize("through", ["write_file", "save_to"])
def test_nothing_is_written_after_cancellation(make, tmp_path, through):
    asked, release = threading.Event(), threading.Event()

    def approve(_):
        asked.set()
        release.wait(5)
        return YES

    if through == "write_file":
        first = write("a.txt")
        first.content.append({**write("b.txt").content[0], "id": "t2"})
    else:
        first = delegate(save_to="a.txt")
    _, chat = writing(make, [first, say("ok")], approve)

    async def go():
        turn = asyncio.create_task(chat.ask("one"))
        await asyncio.to_thread(asked.wait, 5)
        turn.cancel()
        await asyncio.sleep(0.05)
        assert not turn.done()  # it waits for the thread
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await turn
        assert chat.changes.interrupted.is_set()
        assert await chat.ask("two") == "ok"
        assert not chat.changes.interrupted.is_set()

    run(go())
    assert not (tmp_path / "a.txt").exists()
    assert not (tmp_path / "b.txt").exists()
    assert chat.messages[0]["content"] == "two"


def test_a_file_written_while_cancelling_is_told(make, tmp_path):
    asked, release = threading.Event(), threading.Event()

    def approve(change):
        if change.path == "b.txt":
            asked.set()
            release.wait(5)
        return YES

    first = write("a.txt")
    first.content.append({**write("b.txt").content[0], "id": "t2"})
    _, chat = writing(make, [first, say("ok")], approve)

    async def go():
        turn = asyncio.create_task(chat.ask("one"))
        await asyncio.to_thread(asked.wait, 5)
        turn.cancel()
        await asyncio.sleep(0.05)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await turn
        await chat.ask("two")

    run(go())
    assert (tmp_path / "a.txt").exists()
    assert not (tmp_path / "b.txt").exists()
    assert chat.messages[0]["content"].endswith(f"{NOTE}a.txt]")


def test_a_second_cancellation_ends_the_wait(make):
    asked, release = threading.Event(), threading.Event()

    def approve(_):
        asked.set()
        release.wait(5)
        return YES

    _, chat = writing(make, [write("a.txt")], approve)

    async def go():
        turn = asyncio.create_task(chat.ask("one"))
        await asyncio.to_thread(asked.wait, 5)
        for _ in range(2):
            turn.cancel()
            await asyncio.sleep(0.05)
        assert turn.done()
        release.set()

    run(go())


def reader(starts, answer="7"):
    """A worker that reads on from the given lines before it answers."""

    def reply(m, r):
        done = (len(r.messages) - 1) // 2
        if done < len(starts):
            return call("read_file", {"path": "./big.log", "start": starts[done]})
        return say(answer)

    return reply


@pytest.mark.parametrize("whole", [True, False])
def test_two_attempts_that_agree_on_a_part_prove_nothing(make, tmp_path, whole):
    numbered(tmp_path, "big.log", 6_000, 40)  # about 3,800 lines fit
    engine = make(FakeBackend(reader([3_001, 4_501] if whole else [3_001])))
    r = run(engine.work(Task("a", "p", files=["big.log"], twice=True, kind="find"), "learn"))
    assert r.ok
    assert (r.outcome, r.note == "") == (("passed", True) if whole else ("partial", False))
    assert {x.outcome for x in engine.learner.history.rows()} == {
        "passed" if whole else "unchecked"
    }
    if not whole:
        assert "4500 of 6000 lines" in r.note


def test_files_of_one_task_share_the_room(make, tmp_path):
    numbered(tmp_path, "a.log", 6_000, 40)
    numbered(tmp_path, "b.log", 10)
    numbered(tmp_path, "c.log", 6_000, 40)
    fake = FakeBackend(lambda m, r: say("x"))
    r = run(make(fake).work(Task("a", "p", files=["a.log", "b.log", "c.log"]), "cheap"))
    prompt = fake.sent[0][1].messages[0]["content"]
    assert len(prompt) < ATTACH_CHARS + 2_000
    assert "b.log: lines 1-10 of 10" in prompt
    assert "a.log: only" in r.note and "c.log: only" in r.note and "b.log" not in r.note
