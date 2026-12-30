"""Single tasks with known answers: one model alone against the router. Costs money.

The router does not know the answers. It checks the form, and for everything but code it accepts
only an answer that two independent attempts agree on. The hidden answer is used for grading only.

    python -m bench.live --set hard --split dev --per-family 2 --budget 0.50 --out tasks.jsonl
"""

import argparse
import asyncio
import json
import random
import re
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from penny_router.backend import AnthropicBackend
from penny_router.budget import Ledger
from penny_router.catalog import find
from penny_router.checks import parse_check, without_fence
from penny_router.cli import api_key
from penny_router.engine import Engine, Task
from penny_router.files import Files
from penny_router.lanes import Lanes

from .hard import generate_hard
from .tasks import SPLITS, BenchTask, generate, version


def grade(t: BenchTask, text: str) -> str:
    """right, format (right, but surrounded by other text) or wrong."""
    if t.truth(text):
        return "right"
    blocks = re.findall(r"```\w*\n.*?```", text, re.S)
    objects = re.findall(r"\{[^{}]*\}", text)
    inside = [without_fence(x) for x in blocks]
    lines = [x.strip(" *`.\"'") for x in text.strip().splitlines()[-1:]]
    labels = [x.rpartition(":")[2].strip(" *`.\"'") for x in lines]
    last = [found[-1] for found in (blocks, inside, objects, lines, labels) if found]
    return "format" if any(t.truth(x) for x in last) else "wrong"


# name: (model working alone or None, how the first model is chosen)
ARMS: dict[str, tuple[str | None, str]] = {
    "haiku": ("haiku", "cheap"),
    "sonnet": ("sonnet", "cheap"),
    "opus": ("opus", "cheap"),
    "haiku first": (None, "cheap"),  # fixed rule: start with Haiku, move up a tier if in doubt
    "learned": (None, "learn"),
}


async def run_arm(backend: Any, usable: set[str], arm: str, tasks: list[BenchTask], a: Any) -> None:
    alone, mode = ARMS[arm]
    files = Files(Path(tempfile.mkdtemp()))  # workers have no files to look at
    engine = Engine(backend, Ledger(Decimal(a.budget)), Lanes(usable), files)
    known = {t.id: t for t in tasks}
    todo = [
        Task(t.id, t.prompt, "light", find(alone) if alone else None, kind=t.kind,
             check=None if alone else parse_check(t.check, files, True),
             twice=not alone and t.family != "code_write")
        for t in tasks
    ]  # fmt: skip
    results = []
    for i in range(0, len(todo), 10):  # in batches, so later tasks can use what was learned
        results += await engine.fan_out(todo[i : i + 10], mode)
    with Path(a.out).open("a", encoding="utf-8") as f:
        for r in results:
            t = known[r.id]
            row = {
                "version": version(), "arm": arm, "set": a.set, "id": r.id, "family": t.family,
                "ok": r.ok, "grade": grade(t, r.text) if r.text else "wrong",
                "route": [m.alias for m in r.tried], "cost": float(r.cost), "why": r.why[:200],
                "answer": r.text[:3000],
            }  # fmt: skip
            f.write(json.dumps(row) + "\n")
    grades = Counter(grade(known[r.id], r.text) if r.ok else "gave up" for r in results)
    print(f"{a.set} {arm}: {len(results)} tasks, ${engine.ledger.spent:.4f}, {dict(grades)}",
          flush=True)  # fmt: skip


async def run(a: argparse.Namespace) -> None:
    backend = AnthropicBackend(api_key())
    usable = await backend.available()
    make = generate if a.set == "ordinary" else generate_hard
    tasks = make(a.split, a.per_family)
    random.Random(0).shuffle(tasks)
    await asyncio.gather(*(run_arm(backend, usable, x, tasks, a) for x in a.arms.split(",")))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--set", choices=("ordinary", "hard"), default="ordinary")
    p.add_argument("--arms", default=",".join(ARMS))
    p.add_argument("--split", choices=SPLITS, default="dev")
    p.add_argument("--per-family", type=int, default=4)
    p.add_argument("--budget", required=True, help="cap in USD for each arm")
    p.add_argument("--out", required=True)
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
