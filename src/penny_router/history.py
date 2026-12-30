"""Remembers how each model did on each kind of task. Prompts and answers are never stored."""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

KINDS = ("find", "extract", "classify", "summarise", "write_code", "write_text", "review",
         "reason", "other")  # fmt: skip
PASSED, FAILED, UNCHECKED = "passed", "failed", "unchecked"
APPROVED, REJECTED = "approved", "rejected"  # later judgment by the user or the coordinator


@dataclass(frozen=True)
class Row:
    """One attempt at a task."""

    kind: str
    model: str
    checked_by: str
    outcome: str
    cost: float
    seconds: float
    level: int = 0  # attempts at this task before this one
    step: str = "first"  # first, repair or takeover
    asked: str = ""  # tier the coordinator asked for
    id: int = 0


_COLUMNS = "kind, model, checked_by, outcome, cost, seconds, level, step, asked"


@dataclass(frozen=True)
class Record:
    kind: str
    model: str
    checked_by: str
    passed: int
    approved: int
    failed: int
    rejected: int
    unchecked: int
    cost: float  # average per attempt
    seconds: float


class History:
    """`path=None` keeps everything in memory."""

    def __init__(self, path: Path | None = None) -> None:
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path or ":memory:", timeout=2, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS attempts (id INTEGER PRIMARY KEY, at REAL, kind TEXT, "
            "model TEXT, checked_by TEXT, outcome TEXT, cost REAL, seconds REAL, level INTEGER)"
        )
        have = {c[1] for c in self._db.execute("PRAGMA table_info(attempts)")}
        if "step" not in have:  # written by an earlier version
            self._db.execute("ALTER TABLE attempts ADD COLUMN step TEXT DEFAULT 'first'")
            self._db.execute("ALTER TABLE attempts ADD COLUMN asked TEXT DEFAULT ''")
            self._db.execute("UPDATE attempts SET step = 'takeover' WHERE level > 0")
        self._db.commit()

    def add(self, r: Row) -> int:
        with self._db:
            new = self._db.execute(
                f"INSERT INTO attempts (at, {_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (time.time(), r.kind, r.model, r.checked_by, r.outcome, r.cost, r.seconds, r.level,
                 r.step, r.asked),
            )  # fmt: skip
        return new.lastrowid or 0

    def rows(self) -> list[Row]:
        """Every attempt, oldest first."""
        return [
            Row(*r) for r in self._db.execute(f"SELECT {_COLUMNS}, id FROM attempts ORDER BY id")
        ]

    def judge(self, row: int, good: bool) -> None:
        """Somebody looked at an accepted answer and found it right or wrong."""
        with self._db:
            self._db.execute(
                "UPDATE attempts SET outcome = ? WHERE id = ? AND outcome != ?",
                (APPROVED if good else REJECTED, row, FAILED),
            )

    def records(self) -> list[Record]:
        return [
            Record(*row)
            for row in self._db.execute(
                "SELECT kind, model, checked_by, SUM(outcome = 'passed'), "
                "SUM(outcome = 'approved'), SUM(outcome = 'failed'),"
                " SUM(outcome = 'rejected'), SUM(outcome = 'unchecked'), AVG(cost), AVG(seconds)"
                " FROM attempts GROUP BY kind, model, checked_by ORDER BY kind, AVG(cost)"
            )
        ]

    def close(self) -> None:
        self._db.close()
