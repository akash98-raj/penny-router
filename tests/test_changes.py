"""Changing files: permission, recording, undo, and what is learned from it."""

import asyncio
import json
import os
import sqlite3

import pytest
from conftest import FakeBackend, call, say

from penny_router.catalog import find
from penny_router.changes import ALL, AUTO, NO, YES, Change, Changes, clean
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
    assert c._content(1)[:2] == (None, None)  # no copy of what was not changed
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


def fail(*args, **kwargs):
    raise PermissionError(13, "in use")


@pytest.mark.parametrize("name", ["os.replace", "shutil.copymode"])
def test_a_write_that_fails_leaves_the_file_whole(changes, monkeypatch, name):
    c = changes()
    file = changes.root / "a.txt"
    file.write_bytes(b"old")
    monkeypatch.setattr(name, fail)
    if name == "shutil.copymode":  # not being able to copy the permissions is no failure
        c.write("a.txt", "new")
        assert file.read_bytes() == b"new"
        return
    with pytest.raises(ToolError, match="could not write: in use"):
        c.write("a.txt", "new")
    assert file.read_bytes() == b"old"
    assert c.entries()[0].state == "failed"
    assert os.listdir(changes.root) == ["a.txt"]


def test_an_undo_that_fails_can_be_tried_again(changes, monkeypatch):
    c = changes()
    file = changes.root / "a.txt"
    file.write_bytes(b"old")
    c.write("a.txt", "new")
    with monkeypatch.context() as m:
        m.setattr("os.replace", fail)
        with pytest.raises(ToolError, match=r"could not undo a\.txt: in use"):
            c.undo()
    assert file.read_bytes() == b"new" and c.entries()[0].state == "applied"
    assert os.listdir(changes.root) == ["a.txt"]
    c.undo()
    assert file.read_bytes() == b"old"


def test_a_file_that_is_not_utf8_is_not_overwritten(changes):
    c = changes()
    file = changes.root / "a.txt"
    file.write_bytes(b"caf\xe9")
    with pytest.raises(ToolError, match=r"a\.txt is not UTF-8 text"):
        c.write("a.txt", "new")
    assert file.read_bytes() == b"caf\xe9" and not c.asked


def test_undo_passes_over_files_changed_since(changes):
    c = changes()
    c.write("c.txt", "1")
    c.write("b.txt", "1")
    c.write("a.txt", "1")
    c.write("a.txt", "2")
    c.write("b.txt", "2")
    (changes.root / "b.txt").write_text("mine")
    (changes.root / "a.txt").write_text("1")  # like before the latest change: still skipped
    assert c.undo() == "deleted c.txt again; skipped, as changed since: b.txt, a.txt"
    assert (changes.root / "a.txt").read_text() == "1"
    with pytest.raises(ToolError, match=r"changed since: b\.txt, a\.txt"):
        c.undo()


def test_undo_passes_over_a_file_that_may_no_longer_be_touched(changes):
    c = changes()
    c.write("a.txt", "1")
    c.write("b.txt", "1")
    (changes.root / "b.txt").write_bytes(b"\0")
    assert c.undo() == "deleted a.txt again; skipped, as changed since: b.txt"


def test_undo_of_one_file(changes):
    c = changes()
    c.write("d/a.txt", "1")
    c.write("d/a.txt", "2")
    c.write("b.txt", "1")
    assert c.undo(os.path.join("d", "a.txt")) == "restored d/a.txt"
    assert (changes.root / "d" / "a.txt").read_text() == "1"
    assert (changes.root / "b.txt").exists()
    with pytest.raises(ToolError, match=r"there is no change to c\.txt to undo"):
        c.undo("c.txt")
    (changes.root / "b.txt").write_text("mine")
    with pytest.raises(ToolError, match=r"b\.txt was changed since"):
        c.undo("b.txt")


class Broken:
    """A database that fails at one kind of statement, or at commit."""

    def __init__(self, db, at):
        self.db, self.at = db, at

    def _check(self, what):
        if what.startswith(self.at):
            raise sqlite3.OperationalError("database or disk is full")

    def execute(self, sql, *args):
        self._check(sql)
        return self.db.execute(sql, *args)

    def commit(self):
        self._check("COMMIT")
        self.db.commit()

    def __getattr__(self, name):
        return getattr(self.db, name)

    def __enter__(self):
        return self.db.__enter__()

    def __exit__(self, *args):
        return self.db.__exit__(*args)


def test_a_locked_database_stops_changes_before_the_file_is_touched(changes):
    c = changes()
    file = changes.root / "a.txt"
    c.write("a.txt", "one")
    c._db.execute("PRAGMA busy_timeout = 0")
    other = sqlite3.connect(changes.root.parent / "changes.db")
    other.execute("BEGIN EXCLUSIVE")
    for act in (lambda: c.write("a.txt", "two"), lambda: c.edit("a.txt", "one", "2"), c.undo):
        with pytest.raises(ToolError, match="could not record the change: database is locked"):
            act()
    assert file.read_text() == "one"
    other.close()
    c.undo()
    assert not file.exists()


@pytest.mark.parametrize("at", ["INSERT", "UPDATE", "COMMIT"])
def test_a_database_failure_never_misreports_the_file(changes, at):
    c = changes()
    file = changes.root / "a.txt"
    c.write("a.txt", "one")
    db, c._db = c._db, Broken(c._db, at)
    if at == "INSERT":
        with pytest.raises(ToolError, match="could not record"):
            c.write("a.txt", "two")
        assert file.read_text() == "one"
    elif at == "UPDATE":
        with pytest.raises(ToolError, match="could not record"):
            c.undo()
        assert file.read_text() == "one" and not db.in_transaction
    else:
        assert c.undo().startswith("deleted a.txt again, but that could not be recorded")
        assert not file.exists() and not db.in_transaction


def test_a_failure_to_note_a_failure_or_to_learn_is_not_the_news(changes, monkeypatch):
    c = changes()

    def locked(*args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(c.learner, "judge", locked)
    assert c.write("a.txt", "one", [1]) == "saved a.txt (+1 -0 lines)"
    assert c.undo() == "deleted a.txt again"
    monkeypatch.setattr(c, "_set", locked)
    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(ToolError, match="could not write"):
        c.write("a.txt", "one")


def test_lines_that_look_like_headers_are_counted():
    change = Change("a.sql", b"-- one\nx\n", b"++ two\nx\n")
    assert change.counts() == (1, 1)


@pytest.mark.parametrize(
    ("before", "after"),
    [(b"a", b"a\n"), (b"a\n", b"a\r\n"), (b"a", b"\xef\xbb\xbfa")],
)
def test_a_change_that_no_line_shows_is_named(before, after):
    assert Change("a", before, after).diff() == (
        "(only the line ends, the final newline or the byte order mark change)"
    )


def test_a_lost_final_newline_is_named_beside_other_changes():
    assert Change("a", b"a\n", b"b").diff().endswith("+b\n(the final newline is removed)")
    assert Change("a", b"a", b"b\n").diff().endswith("+b\n(the final newline is added)")
    assert "newline" not in Change("a", None, b"b").diff()


def test_clean():
    assert clean("a\tb\nc\r\x1b") == "a    b\nc\ufffd\ufffd"


@pytest.mark.parametrize(("while_asked", "answer"), [(False, YES), (True, YES), (True, NO)])
def test_an_interrupted_change_is_dropped(changes, monkeypatch, while_asked, answer):
    c = changes()
    asked = []

    def approve(change):
        asked.append(change)
        c.interrupted.set()
        return answer

    c.approve = approve
    monkeypatch.setattr(c.learner, "judge", fail)
    if not while_asked:
        c.interrupted.set()
    with pytest.raises(ToolError, match="interrupted by the user"):
        c.write("a.txt", "x", [1])
    assert len(asked) == while_asked
    assert not c.entries() and not (changes.root / "a.txt").exists()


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


def test_a_read_only_file_is_left_alone(changes):
    file = changes.root / "a.txt"
    file.write_text("old")
    file.chmod(0o444)
    if os.access(file, os.W_OK):
        pytest.skip("this user may write to every file")
    with pytest.raises(ToolError, match="read-only"):
        changes().write("a.txt", "new")
    assert file.read_text() == "old"
    file.chmod(0o644)
