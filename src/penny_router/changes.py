"""Changes to files: shown to the user first, recorded, and undoable.

The user's decisions are also the best evidence there is about a worker's answer, so they are
passed on to the learner: approving a change confirms the answer, declining or undoing rejects it.
"""

import difflib
import errno
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .files import MAX_FILE, Files, ToolError
from .learn import Learner

APPLIED, DECLINED, UNDONE, FAILED = "applied", "declined", "undone", "failed"
YES, NO, ALL = "yes", "no", "all"  # all: also every later change of this session
AUTO = "auto"  # allowed in advance, nobody looked at it
DIFF_LINES = 80

_PATH = {"type": "string", "description": "Path relative to the project folder"}
WRITE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "write_file",
        "description": "Create a text file or replace its whole content. {{id}} in the content "
        "inserts the answer of that task.",
        "input_schema": {
            "type": "object",
            "properties": {"path": _PATH, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "Replace `old`, which must appear exactly once in the file, by `new`. "
        "Leave out the line numbers that read_file shows.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _PATH,
                "old": {"type": "string"},
                "new": {"type": "string"},
            },
            "required": ["path", "old", "new"],
        },
    },
]


def clean(text: str) -> str:
    """For the terminal: without control characters, which could hide or fake text."""
    text = text.replace("\t", "    ")
    return "".join(c if c == "\n" or c.isprintable() else "\N{REPLACEMENT CHARACTER}"
                   for c in text)  # fmt: skip


@dataclass(frozen=True)
class Change:
    path: str
    before: bytes | None  # None if the file is new
    after: bytes

    def counts(self) -> tuple[int, int]:
        """(lines added, lines removed)"""
        rows = self._rows()[2:]  # the two file headers; a changed line may look like one
        return sum(r.startswith("+") for r in rows), sum(r.startswith("-") for r in rows)

    def _rows(self) -> list[str]:
        old, new = (x.decode("utf-8-sig", "replace").splitlines() for x in (self.before or b"",
                                                                       self.after))  # fmt: skip
        return list(difflib.unified_diff(old, new, lineterm="", n=2))

    def diff(self) -> str:
        """What the user is asked to approve, safe to print."""
        rows = self._rows()[2:]
        if not rows and self.before is not None:  # the lines alone do not show every change
            return "(only the line ends, the final newline or the byte order mark change)"
        more = [f"... {len(rows) - DIFF_LINES} more lines"] if len(rows) > DIFF_LINES else []
        if self.before and self.after:
            had, has = (x.endswith((b"\n", b"\r")) for x in (self.before, self.after))
            if had != has:
                more.append(f"(the final newline is {'added' if has else 'removed'})")
        return clean("\n".join(rows[:DIFF_LINES] + more))


@dataclass(frozen=True)
class Entry:
    id: int
    at: float
    path: str
    state: str
    added: int
    removed: int


class Changes:
    def __init__(
        self,
        files: Files,
        learner: Learner,
        approve: Callable[[Change], str],
        path: Path | None = None,
    ) -> None:
        self.files = files
        self.learner = learner
        self.approve = approve
        self._always = False
        self.interrupted = threading.Event()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        # Tools run in a thread, but never two at a time.
        self._db = sqlite3.connect(path or ":memory:", timeout=5, check_same_thread=False)
        with self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS changes (id INTEGER PRIMARY KEY, at REAL, root TEXT, "
                "path TEXT, state TEXT, added INTEGER, removed INTEGER, before BLOB, after BLOB, "
                "attempts TEXT)"
            )

    def write(self, path: str, content: str, attempts: Sequence[int] = ()) -> str:
        """`attempts`: the history rows of the workers whose answers are in the content."""
        target = self.files.target(path)
        before = target.read_bytes() if target.exists() else None
        if before is not None:
            _utf8(before, path)  # what cannot be read would be lost without showing in the diff
        return self._apply(target, before, _encode(content, before), attempts)

    def edit(self, path: str, old: str, new: str) -> str:
        target = self.files.target(path)
        if not target.exists():
            raise ToolError(f"{path} does not exist")
        before = target.read_bytes()
        text = _utf8(before, path)
        if _windows_lines(before):
            text, old = text.replace("\r\n", "\n"), old.replace("\r\n", "\n")
        found = text.count(old) if old else 0
        if found != 1:
            raise ToolError(f"`old` appears {found} times in {path}, it must appear exactly once")
        return self._apply(target, before, _encode(text.replace(old, new), before), ())

    def _apply(
        self, target: Path, before: bytes | None, after: bytes, attempts: Sequence[int]
    ) -> str:
        if len(after) > MAX_FILE:
            raise ToolError(f"more than {MAX_FILE // 1_000_000} MB")
        if after == before:
            return "no change, the file already has this content"
        change = Change(target.relative_to(self.files.root).as_posix(), before, after)
        self._stop_if_interrupted()
        answer = YES if self._always else self.approve(change)
        self._stop_if_interrupted()  # it may have come while the user was being asked
        if answer == NO:
            with suppress(sqlite3.Error):  # that it was declined matters more than the record
                self._record(change, DECLINED, attempts)
            self._learn(attempts, False)
            raise ToolError("the user declined this change")
        if (target.read_bytes() if target.exists() else None) != before:
            raise ToolError("the file was changed by someone else in the meantime, read it again")
        try:
            id = self._record(change, APPLIED, attempts)  # first, so that it can always be undone
        except sqlite3.Error as e:
            raise ToolError(f"could not record the change: {e}") from e
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            _replace(target, after)
        except OSError as e:
            with suppress(sqlite3.Error):  # the failed write is what has to be reported
                self._set(id, FAILED)
            raise ToolError(f"could not write: {e.strerror}") from e
        if answer == YES and not self._always:  # a general yes says nothing about this answer
            self._learn(attempts, True)
        self._always = self._always or answer == ALL
        added, removed = change.counts()
        return f"saved {change.path} (+{added} -{removed} lines)"

    def undo(self, path: str | None = None) -> str:
        """Take back the latest change of `path`, or the latest one that can still be taken back.

        A file that was changed since is left as it is.
        """
        try:
            return self._undo_latest() if path is None else self._undo_file(path)
        except sqlite3.Error as e:
            raise ToolError(f"could not record the change: {e}") from e

    def _undo_file(self, path: str) -> str:
        target = self.files.target(path)
        name = target.relative_to(self.files.root).as_posix()
        row = self._db.execute(
            "SELECT id FROM changes WHERE root = ? AND state = ? AND path = ? "
            "ORDER BY id DESC LIMIT 1", (str(self.files.root), APPLIED, name),
        ).fetchone()  # fmt: skip
        if not row:
            raise ToolError(f"there is no change to {path} to undo")
        before, after, attempts = self._content(row[0])
        try:
            same = target.exists() and target.read_bytes() == after
        except OSError as e:
            raise ToolError(f"could not read {name}: {e.strerror}") from e
        if not same:
            raise ToolError(f"{name} was changed since, so it is left as it is")
        return self._restore(row[0], name, target, before, attempts)

    def _undo_latest(self) -> str:
        rows = self._db.execute(
            "SELECT id, path FROM changes WHERE root = ? AND state = ? ORDER BY id DESC",
            (str(self.files.root), APPLIED),
        ).fetchall()  # without the contents, which may be large
        if not rows:
            raise ToolError("there is nothing to undo in this folder")
        skipped: list[str] = []
        for id, name in rows:
            if name in skipped:  # an older change must not overwrite what was done since
                continue
            try:
                target = self.files.target(name)
                before, after, attempts = self._content(id)
                same = target.exists() and target.read_bytes() == after
            except (ToolError, OSError):
                same = False
            if same:
                done = self._restore(id, name, target, before, attempts)
                note = f"; skipped, as changed since: {', '.join(skipped)}" if skipped else ""
                return done + note
            skipped.append(name)
        raise ToolError(f"nothing can be undone, changed since: {', '.join(skipped)}")

    def _content(self, id: int) -> tuple[bytes | None, bytes, str]:
        return self._db.execute(
            "SELECT before, after, attempts FROM changes WHERE id = ?", (id,)
        ).fetchone()

    def _restore(
        self, id: int, path: str, target: Path, before: bytes | None, attempts: str
    ) -> str:
        done = f"deleted {path} again" if before is None else f"restored {path}"
        # The state first: if the database is locked or full, the file is not touched.
        self._db.execute("BEGIN EXCLUSIVE")
        try:
            self._db.execute("UPDATE changes SET state = ? WHERE id = ?", (UNDONE, id))
            if before is None:
                target.unlink()
            else:
                _replace(target, before)
        except BaseException as e:
            with suppress(sqlite3.Error):
                self._db.rollback()
            if isinstance(e, OSError):
                raise ToolError(f"could not undo {path}: {e.strerror}") from e
            raise
        try:
            self._db.commit()
        except sqlite3.Error as e:  # the file is restored already, so this is not a failed undo
            with suppress(sqlite3.Error):
                self._db.rollback()
            done += f", but that could not be recorded: {e}"
        self._learn([int(a) for a in attempts.split()], False)
        return done

    def entries(self, last: int = 20) -> list[Entry]:
        """The latest changes in this folder, newest first."""
        rows = self._db.execute(
            "SELECT id, at, path, state, added, removed FROM changes WHERE root = ? "
            "ORDER BY id DESC LIMIT ?", (str(self.files.root), last),
        )  # fmt: skip
        return [Entry(*r) for r in rows]

    def close(self) -> None:
        self._db.close()

    def _stop_if_interrupted(self) -> None:
        if self.interrupted.is_set():
            raise ToolError("interrupted by the user")

    def _record(self, c: Change, state: str, attempts: Sequence[int]) -> int:
        # Contents are kept to undo a change. Nothing was changed here, so nothing is kept.
        before, after = (None, None) if state == DECLINED else (c.before, c.after)
        with self._db:
            new = self._db.execute(
                "INSERT INTO changes (at, root, path, state, added, removed, before, after, "
                "attempts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (time.time(), str(self.files.root), c.path, state, *c.counts(), before, after,
                 " ".join(map(str, attempts))),
            )  # fmt: skip
        return new.lastrowid or 0

    def _set(self, id: int, state: str) -> None:
        with self._db:
            self._db.execute("UPDATE changes SET state = ? WHERE id = ?", (state, id))

    def _learn(self, attempts: Sequence[int], good: bool) -> None:
        for id in attempts:
            with suppress(sqlite3.Error):  # a lesson lost must not look like a change that failed
                self.learner.judge(id, good)


def _utf8(data: bytes, path: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ToolError(f"{path} is not UTF-8 text") from e


def _replace(target: Path, data: bytes) -> None:
    """Write beside the target and then swap, so that a failure leaves the old file whole."""
    if target.exists() and not os.access(target, os.W_OK):  # the swap alone would ignore that
        raise PermissionError(errno.EACCES, "the file is read-only")
    temp = target.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with open(temp, "xb") as f:  # unlike tempfile, gives a new file the usual permissions
            f.write(data)
        if target.exists():
            with suppress(OSError):
                shutil.copymode(target, temp)
        os.replace(temp, target)
    except BaseException:
        with suppress(OSError):
            temp.chmod(0o600)  # Windows does not delete a read-only file
            temp.unlink()
        raise


def _windows_lines(data: bytes | None) -> bool:
    return bool(data) and b"\r\n" in data and not re.search(rb"(?<!\r)\n", data)


def _encode(text: str, before: bytes | None) -> bytes:
    """Keep the line ends and the byte order mark that the file already has."""
    if _windows_lines(before):
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    data = text.encode("utf-8", "replace")
    mark = b"\xef\xbb\xbf"
    return mark + data if (before or b"").startswith(mark) and not data.startswith(mark) else data
