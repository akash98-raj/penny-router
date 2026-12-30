"""Changes to files: shown to the user first, recorded, and undoable.

The user's decisions are also the best evidence there is about a worker's answer, so they are
passed on to the learner: approving a change confirms the answer, declining or undoing rejects it.
"""

import difflib
import re
import sqlite3
import time
from collections.abc import Callable, Sequence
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


@dataclass(frozen=True)
class Change:
    path: str
    before: bytes | None  # None if the file is new
    after: bytes

    def counts(self) -> tuple[int, int]:
        """(lines added, lines removed)"""
        rows = [r for r in self._rows() if not r.startswith(("+++", "---"))]
        return sum(r[0] == "+" for r in rows if r), sum(r[0] == "-" for r in rows if r)

    def _rows(self) -> list[str]:
        old, new = (x.decode("utf-8", "replace").splitlines() for x in (self.before or b"",
                                                                       self.after))  # fmt: skip
        return list(difflib.unified_diff(old, new, lineterm="", n=2))

    def diff(self) -> str:
        """For the terminal: without control characters, which could hide or fake text."""
        rows = self._rows()[2:]
        more = [f"... {len(rows) - DIFF_LINES} more lines"] if len(rows) > DIFF_LINES else []
        text = "\n".join(rows[:DIFF_LINES] + more).replace("\t", "    ")
        return "".join(c if c == "\n" or c.isprintable() else "\N{REPLACEMENT CHARACTER}"
                       for c in text)  # fmt: skip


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
        return self._apply(target, before, _encode(content, before), attempts)

    def edit(self, path: str, old: str, new: str) -> str:
        target = self.files.target(path)
        if not target.exists():
            raise ToolError(f"{path} does not exist")
        before = target.read_bytes()
        try:
            text = before.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ToolError(f"{path} is not UTF-8 text") from e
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
        answer = YES if self._always else self.approve(change)
        if answer == NO:
            self._record(change, DECLINED, attempts)
            self._learn(attempts, False)
            raise ToolError("the user declined this change")
        if (target.read_bytes() if target.exists() else None) != before:
            raise ToolError("the file was changed by someone else in the meantime, read it again")
        id = self._record(change, APPLIED, attempts)  # first, so that it can always be undone
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(after)
        except OSError as e:
            self._set(id, FAILED)
            raise ToolError(f"could not write: {e.strerror}") from e
        if answer == YES and not self._always:  # a general yes says nothing about this answer
            self._learn(attempts, True)
        self._always = self._always or answer == ALL
        added, removed = change.counts()
        return f"saved {change.path} (+{added} -{removed} lines)"

    def undo(self) -> str:
        """Take back the latest change in this folder, unless the file was changed since."""
        row = self._db.execute(
            "SELECT id, path, before, after, attempts FROM changes WHERE root = ? AND state = ? "
            "ORDER BY id DESC LIMIT 1", (str(self.files.root), APPLIED),
        ).fetchone()  # fmt: skip
        if not row:
            raise ToolError("there is nothing to undo in this folder")
        id, path, before, after, attempts = row
        target = self.files.target(path)
        if not target.exists() or target.read_bytes() != after:
            raise ToolError(f"{path} was changed since, so it is left as it is")
        if before is None:
            target.unlink()
        else:
            target.write_bytes(before)
        self._set(id, UNDONE)
        self._learn([int(a) for a in attempts.split()], False)
        return f"deleted {path} again" if before is None else f"restored {path}"

    def entries(self, last: int = 20) -> list[Entry]:
        """The latest changes in this folder, newest first."""
        rows = self._db.execute(
            "SELECT id, at, path, state, added, removed FROM changes WHERE root = ? "
            "ORDER BY id DESC LIMIT ?", (str(self.files.root), last),
        )  # fmt: skip
        return [Entry(*r) for r in rows]

    def close(self) -> None:
        self._db.close()

    def _record(self, c: Change, state: str, attempts: Sequence[int]) -> int:
        with self._db:
            new = self._db.execute(
                "INSERT INTO changes (at, root, path, state, added, removed, before, after, "
                "attempts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (time.time(), str(self.files.root), c.path, state, *c.counts(), c.before, c.after,
                 " ".join(map(str, attempts))),
            )  # fmt: skip
        return new.lastrowid or 0

    def _set(self, id: int, state: str) -> None:
        with self._db:
            self._db.execute("UPDATE changes SET state = ? WHERE id = ?", (state, id))

    def _learn(self, attempts: Sequence[int], good: bool) -> None:
        for id in attempts:
            self.learner.judge(id, good)


def _windows_lines(data: bytes | None) -> bool:
    return bool(data) and b"\r\n" in data and not re.search(rb"(?<!\r)\n", data)


def _encode(text: str, before: bytes | None) -> bytes:
    """Keep the line ends and the byte order mark that the file already has."""
    if _windows_lines(before):
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    data = text.encode("utf-8", "replace")
    mark = b"\xef\xbb\xbf"
    return mark + data if (before or b"").startswith(mark) and not data.startswith(mark) else data
