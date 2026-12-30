"""Sends the same small, script-checked tasks to every model."""

import asyncio
import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal

from .backend import CallFailed, Request
from .budget import BudgetExceeded
from .catalog import Model
from .engine import Engine
from .history import FAILED, PASSED, Row

MAX_OUTPUT = 3_000


def _json(text: str) -> object:
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _embedded(text: str) -> list[object]:
    """Final answers that can be read out of a longer reply: its JSON and its last number."""
    found = [_json(m) for m in re.findall(r"\{[^{}]*\}|\[[^\[\]]*\]", text)[-1:]]
    return found + [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)[-1:]]


@dataclass(frozen=True)
class Case:
    name: str
    kind: str
    prompt: str
    expected: object

    def grade(self, text: str) -> str:
        """exact: right and in the requested format; loose: right with extra text; or wrong."""
        if _json(text) == self.expected:
            return "exact"
        return "loose" if self.expected in _embedded(text) else "wrong"


CASES = (
    Case(
        "extract",
        "extract",
        "Return only JSON with keys order (string), total (number) and items (integer, the total "
        "quantity).\n\nHi, order A-7731 arrived: 3 fuses at 2.50 each and 2 relays at 11.25 each. "
        "Shipping of 4.90 was refunded, so please ignore it. My older order A-7713 is fine.",
        {"order": "A-7731", "total": 30, "items": 5},
    ),
    Case(
        "classify",
        "classify",
        "Label each message as bug, billing or other. Return only a JSON list of labels.\n"
        "1. I was charged twice this month.\n2. The export button does nothing.\n"
        "3. Do you have an office in Lyon?\n4. The app crashes when I log in.",
        ["billing", "bug", "other", "bug"],
    ),
    Case(
        "reason",
        "reason",
        "A pump fills a tank in 6 hours and a second pump in 4 hours. A leak empties the full tank "
        "in 12 hours. All three start on an empty tank. After how many hours is it full? "
        "Return only the number.",
        3,
    ),
)


@dataclass
class Outcome:
    model: Model
    case: str
    grade: str  # exact, loose, wrong or error
    seconds: float
    cost: Decimal
    note: str = ""


async def probe(engine: Engine, models: list[Model], repeat: int = 1) -> list[Outcome]:
    async def one(model: Model, case: Case) -> Outcome:
        await engine.lanes.acquire(model.tier, "auto", model)
        t0 = time.monotonic()
        try:
            req = Request("Answer exactly in the requested format.",
                          [{"role": "user", "content": case.prompt}],
                          max_tokens=MAX_OUTPUT)  # fmt: skip
            reply, cost = await engine.once(model, req, "probe")
            grade = case.grade(reply.text)
            outcome = PASSED if grade == "exact" else FAILED
            seconds = time.monotonic() - t0
            engine.learner.record(Row(case.kind, model.id, "probe", outcome, float(cost), seconds))
            note = reply.text or str(reply.stop_reason) if grade == "wrong" else ""
            return Outcome(model, case.name, grade, time.monotonic() - t0, cost, note)
        except (CallFailed, BudgetExceeded) as e:
            cost = e.cost if isinstance(e, CallFailed) else Decimal(0)
            return Outcome(model, case.name, "error", time.monotonic() - t0, cost, str(e))
        finally:
            await engine.lanes.release(model)

    return list(
        await asyncio.gather(*(one(m, c) for _ in range(repeat) for m in models for c in CASES))
    )
