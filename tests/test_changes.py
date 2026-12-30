"""Changing files: permission, recording, undo, and what is learned from it."""

import asyncio
import json

import pytest
from conftest import FakeBackend, call, say

from penny_router.catalog import find
from penny_router.changes import ALL, AUTO, NO, YES, Change, Changes
from penny_router.chat import Chat
from penny_router.engine import WORKER_SYSTEM
from penny_router.files import Files, ToolError
from penny_router.history import History, Row
from penny_router.learn import FIRST, Learner

run = asyncio.run
HAIKU = find("haiku")


@pytest.fixture
def changes(tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    def open_(answer=YES):
        asked = []

        def approve(change):
            asked.append(change)
            return answer

        c = Changes(Files(root), Learner(History()), approve, tmp_path / "changes.db")
        c.asked = asked
        return c

    open_.root = root
    return open_


def test_write_edit_and_undo_in_a_later_session(changes):
    file = changes.root / "a" / "b.txt"
    one = changes()
    assert one.write("a/b.txt", "x\ny\n") == "saved a/b.txt (+2 -0 lines)"
    assert one.edit("a/b.txt", "y", "z") == "saved a/b.txt (+1 -1 lines)"
    assert file.read_text() == "x\nz\n"
    one.close()
    two = changes()
    two.undo()
    assert file.read_text() == "x\ny\n"
    two.undo()
    assert not file.exists()
    with pytest.raises(ToolError, match="nothing to undo"):
        two.undo()
    assert [e.state for e in two.entries()] == ["undone", "undone"]


def test_a_declined_change_is_not_made_and_all_stops_the_questions(changes):
    c = changes(NO)
    with pytest.raises(ToolError, match="declined"):
        c.write("a.txt", "x")
    assert not (changes.root / "a.txt").exists()
    assert c.entries()[0].state == "declined"
    c = changes(ALL)
    c.write("a.txt", "x")
    c.write("b.txt", "x")
    assert len(c.asked) == 1


def test_undo_never_overwrites_later_work(changes):
    c = changes()
    c.write("a.txt", "one")
    (changes.root / "a.txt").write_text("mine")
    with pytest.raises(ToolError, match="changed since"):
        c.undo()
    assert (changes.root / "a.txt").read_text() == "mine"


def test_a_file_changed_while_the_user_decides_is_left_alone(changes):
    c = changes()
    file = changes.root / "a.txt"
    file.write_text("old")

    def approve(change):
        file.write_text("mine")
        return YES

    c.approve = approve
    with pytest.raises(ToolError, match="in the meantime"):
        c.write("a.txt", "new")
    assert file.read_text() == "mine"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"a\r\nb\r\n", b"a\r\nc\r\nd\r\n"),
        (b"a\nb\n", b"a\nc\nd\n"),
        (b"\xef\xbb\xbfa\nb\n", b"\xef\xbb\xbfa\nc\nd\n"),
    ],
)
def test_line_ends_and_byte_order_mark_are_kept(changes, before, after):
    file = changes.root / "a.txt"
    file.write_bytes(before)
    changes().edit("a.txt", "b\n", "c\nd\n")
    assert file.read_bytes() == after


@pytest.mark.parametrize(("old", "times"), [("a", 2), ("q", 0), ("", 0)])
def test_an_edit_needs_exactly_one_match(changes, old, times):
    (changes.root / "a.txt").write_text("a a")
    with pytest.raises(ToolError, match=f"appears {times} times"):
        changes().edit("a.txt", old, "b")


@pytest.mark.parametrize(
    "path",
    ["../x.txt", ".env", "sub/server.key", "server.key.", "server.key ", "a.txt:hidden", "NUL",
     "com1.txt", ".git/hooks/pre-commit", "//server/share/x", "folder", ".", "", "blob.bin"],
)  # fmt: skip
def test_protected_and_odd_places_cannot_be_written(changes, path):
    (changes.root / "folder").mkdir()
    (changes.root / "blob.bin").write_bytes(b"\0\1")
    c = changes()
    with pytest.raises(ToolError):
        c.write(path, "x")
    assert not c.asked


def test_a_diff_cannot_play_tricks_on_the_terminal():
    text = Change("a", b"", "\x1b[2Jhidden\r\u202eevil\n".encode()).diff()
    assert "\x1b" not in text and "\r" not in text and "\u202e" not in text


def proven(learner):
    rate, worth, _ = learner.estimate(HAIKU, FIRST, "write_text", "light", "proven")
    return round(worth) - 4, rate


@pytest.mark.parametrize(
    ("answer", "undo", "results", "better"),
    [
        (YES, False, 5, True),
        (NO, False, 5, False),
        (ALL, False, 0, None),
        (AUTO, False, 0, None),
        (YES, True, 5, False),
    ],
)
def test_the_users_decision_teaches_the_router(changes, answer, undo, results, better):
    c = changes(answer)
    before = proven(c.learner)[1]
    for i in range(5):
        row = Row("write_text", HAIKU.id, "none", "unchecked", 0.001, 1, 0, FIRST, "light")
        try:
            c.write(f"{i}.txt", "x", [c.learner.record(row)])
        except ToolError:
            assert answer == NO
    if undo:
        for _ in range(5):
            c.undo()
    n, rate = proven(c.learner)
    assert n == results
    assert better is None or (rate > before) is better


# Through the conversation


@pytest.fixture
def chat(make, tmp_path):
    def _chat(script, worker=lambda m, r: say("```\nanswer\n```"), answer=YES):
        steps = iter(script)
        fake = FakeBackend(lambda m, r: worker(m, r) if r.system == WORKER_SYSTEM else next(steps))
        engine = make(fake)
        changes = Changes(engine.files, engine.learner, lambda c: answer)
        return Chat(engine, find("opus"), changes=changes)

    return _chat


def task(**kw):
    t = {"id": "t", "prompt": "p", "tier": "light", "kind": "write_text", **kw}
    return call("delegate", {"tasks": [t]})


def result(chat, n=2):
    return chat.messages[n]["content"][0]["content"]


def test_workers_answers_go_to_files_without_being_shown_to_the_coordinator(chat, tmp_path):
    (tmp_path / "in").mkdir()
    for n in ("a.log", "b.log"):
        (tmp_path / "in" / n).write_text("x")
    c = chat([task(each="in/*.log", save_to="{dir}/{name}.md"), say("ok")])
    run(c.ask("go"))
    assert (tmp_path / "in" / "a.md").read_text() == "answer\n"
    assert (tmp_path / "in" / "b.md").read_text() == "answer\n"
    report = json.loads(result(c))
    assert [r["file"] for r in report] == [f"saved in/{n}.md (+1 -0 lines)" for n in "ab"]
    assert "answer" not in result(c)


def test_write_file_can_insert_an_answer(chat, tmp_path):
    steps = [
        task(),
        call("write_file", {"path": "one.txt", "content": "{{t}}"}, id="w1"),
        call("write_file", {"path": "two.txt", "content": "Title\n{{t}}\n"}, id="w2"),
        say("ok"),
    ]
    c = chat(steps)
    run(c.ask("go"))
    assert (tmp_path / "one.txt").read_text() == "answer\n"
    assert (tmp_path / "two.txt").read_text() == "Title\n```\nanswer\n```\n"
    assert c.engine.learner.estimate(HAIKU, FIRST, "write_text", "light", "proven")[1] > 4


def test_a_declined_answer_is_reported_as_not_saved(chat, tmp_path):
    c = chat([task(save_to="x.md"), say("ok")], answer=NO)
    run(c.ask("go"))
    assert not (tmp_path / "x.md").exists()
    assert "NOT SAVED" in result(c)


@pytest.mark.parametrize(
    ("save_to", "says"),
    [("same.md", "same file"), ("../{name}.md", "outside"), (".env", "blocked"), (3, "path")],
)
def test_bad_targets_are_refused_before_anything_is_spent(chat, tmp_path, save_to, says):
    for n in ("a.log", "b.log"):
        (tmp_path / n).write_text("x")
    c = chat([task(each="*.log", save_to=save_to), say("ok")])
    run(c.ask("go"))
    assert says in result(c)
    assert not c.done


def test_without_permission_there_are_no_tools_to_change_files(make, tmp_path):
    steps = iter([call("write_file", {"path": "a", "content": "b"}), task(save_to="a"), say("ok")])
    fake = FakeBackend(lambda m, r: next(steps))
    c = Chat(make(fake), find("opus"))
    run(c.ask("go"))
    assert not (tmp_path / "a").exists()
    assert "unknown tool" in result(c)
    assert "read only" in result(c, 4)
    assert "You cannot change files." in fake.sent[0][1].system
