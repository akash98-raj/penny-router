"""Whole jobs through the real chat: does delegating beat one model doing everything itself?

Every job is a folder of files and one request, as a user would type it. The share of right items
is computed from known answers. Costs money: see --budget, a cap per job.

    python -m bench.jobs --split dev --arms penny,opus --jobs logs --rounds 1 --out jobs.jsonl
"""

import argparse
import asyncio
import json
import random
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from penny_router.backend import AnthropicBackend, CallFailed
from penny_router.budget import BudgetExceeded, Ledger
from penny_router.catalog import find
from penny_router.chat import Chat
from penny_router.checks import parse_check, value_of
from penny_router.cli import api_key
from penny_router.engine import Engine, Task
from penny_router.files import Files, ToolError
from penny_router.history import History
from penny_router.lanes import Lanes
from penny_router.learn import Learner

from .tasks import FAMILIES, SPLITS, BenchTask, version

# name: (coordinator, works alone, effort)
ARMS = {
    "penny": ("opus", False, "medium"),
    "penny-sonnet": ("sonnet", False, "medium"),
    "opus": ("opus", True, "medium"),
    "opus-low": ("opus", True, "low"),
    "sonnet": ("sonnet", True, "medium"),
    "haiku": ("haiku", True, "medium"),
}
SCRIPT = "script"  # no coordinator: what a few lines of code with a fixed prompt would do


@dataclass
class Job:
    files: dict[str, str]
    prompt: str
    items: dict[str, Callable[[str], bool]]  # item: is this answer right?
    read: Callable[[str], dict[str, str]]  # answers per item from the final reply
    each: str = ""  # the prompt for a single file, for the arm without a coordinator
    check: dict[str, Any] | None = None


def read_json(text: str) -> dict[str, str]:
    """The last JSON object in the reply. Text around it does no harm."""
    last: dict[str, Any] = {}
    at = text.find("{")
    while at >= 0:
        try:
            last, end = json.JSONDecoder().raw_decode(text, at)
        except ValueError:
            end = at + 1
        at = text.find("{", end)
    return {k: v if isinstance(v, str) else json.dumps(v) for k, v in last.items()}


def read_code(text: str) -> dict[str, str]:
    out = {}
    for block in re.findall(r"```(?:python|py)\n.*?```", text, re.DOTALL):
        for name in re.findall(r"^def (\w+)\(", block, re.MULTILINE):
            out.setdefault(name, block)
    return out


def _tasks(family: str, seed: str, n: int, step: int = 1) -> list[BenchTask]:
    kind, make = FAMILIES[family]
    return [
        BenchTask(str(i), family, kind, True, *make(random.Random(f"{seed}:{i}"), True, i))
        for i in range(0, n * step, step)
    ]


def logs(seed: str) -> Job:
    files, items = {}, {}
    for f in range(8):
        rng = random.Random(f"{seed}:{f}")
        lines, last = [], {}
        second = 0
        ids = rng.sample(range(1000, 9999), 75)
        plan = [r for r in ids for _ in range(rng.choice([1, 1, 2, 3]))]
        rng.shuffle(plan)
        tries = dict.fromkeys(ids, 0)
        for r in plan:
            second += rng.randrange(1, 9)
            tries[r] += 1
            code = rng.choice(["E_AUTH", "E_CONN", "E_DISK", "E_TIMEOUT"])
            last[r] = rng.choice([None, code])
            result = f"result=fail code={last[r]}" if last[r] else "result=ok"
            clock = f"{9 + second // 3600:02}:{second // 60 % 60:02}:{second % 60:02}"
            lines.append(f"{clock} req=r-{r} attempt={tries[r]} {result}")
        name = f"logs/service-{f + 1}.log"
        files[name] = "\n".join(lines) + "\n"
        want = sum(x == "E_AUTH" for x in last.values())
        items[name] = lambda text, want=want: text.strip() == str(want)
    return Job(
        files,
        "The folder logs has 8 service logs. Requests are retried; only the attempt with the "
        "highest number decides how a request ended. For each log, count the requests whose last "
        "attempt failed with code E_AUTH. Finish with one JSON object that maps each file path "
        "(like logs/service-1.log) to its count.",
        items,
        read_json,
        "Requests are retried; only the attempt with the highest number decides how a request "
        "ended. Count the requests in this log whose last attempt failed with code E_AUTH. Return "
        "only the number.",
    )


def _folder(
    family: str, folder: str, n: int, prompt: str, each: str, check: dict[str, Any] | None = None
) -> Callable[[str], Job]:
    def make(seed: str) -> Job:
        tasks = _tasks(family, seed, n)
        names = [f"{folder}/{i + 1:02}.txt" for i in range(n)]
        return Job(
            {name: t.prompt + "\n" for name, t in zip(names, tasks, strict=True)},
            prompt.format(n=n, folder=folder),
            {name: t.truth for name, t in zip(names, tasks, strict=True)},
            read_json,
            each,
            check,
        )

    return make


orders = _folder(
    "invoice_extract",
    "orders",
    14,
    "The folder {folder} has {n} e-mail threads about orders, 01.txt to {n}.txt. Each file ends "
    "with the rules for working out that order. Work out every order. Finish with one JSON object "
    "that maps each file path (like {folder}/01.txt) to an object with order_id, item_count and "
    "total.",
    "Work out the order in this e-mail thread by the rules at its end. Return only a JSON object "
    "with order_id, item_count and total.",
    {"type": "json", "keys": ["order_id", "item_count", "total"]},
)
tickets = _folder(
    "ticket_classify",
    "tickets",
    16,
    "The folder {folder} has {n} support tickets, 01.txt to {n}.txt. Each file starts with the "
    "policy that applies to that ticket. Label every ticket by its policy. Finish with one JSON "
    "object that maps each file path (like {folder}/01.txt) to its label.",
    "Label this support ticket by the policy at the start of the file. Return only the label.",
)


def functions(seed: str) -> Job:
    """Specs differ in names, so that each function can be told apart in the reply."""
    tasks, files = {}, {}
    for t in _tasks("code_write", seed, 3, step=2):
        name = re.search(r"^def (\w+)\(", t.reference, re.MULTILINE)
        assert name
        tasks[name[1]] = t.truth
        files[f"specs/{name[1]}.md"] = t.prompt + "\n"
    assert len(files) == 3
    return Job(
        files,
        f"The folder specs has {len(files)} specifications of Python functions: "
        f"{', '.join(files)}. Write all of them. Show each function in a Python code block of its "
        "own.",
        tasks,
        read_code,
        "Write the function specified in this file. Return only one Python code block.",
    )


def question(seed: str) -> Job:
    """A single small question, where delegating can only cost more."""
    (t,) = _tasks("table_query", seed, 1)
    return Job({}, t.prompt, {"answer": t.truth}, lambda text: {"answer": text})


JOBS = {
    "logs": logs, "orders": orders, "tickets": tickets, "functions": functions,
    "question": question,
}  # fmt: skip


def last_json(text: str) -> str:
    objects = re.findall(r"\{[^{}]*\}", text)
    return objects[-1] if objects else text


async def script(engine: Engine, job: Job) -> tuple[dict[str, str], str]:
    """Haiku on every file, twice; if the two differ, Sonnet and then Opus. Code only once."""
    code = job.read is read_code
    check = parse_check(job.check, engine.files, False) if job.check else None
    tasks = [
        Task(path, job.each, "light", files=[path], check=check, twice=not code)
        for path in job.files
    ] or [Task("answer", job.prompt, "light", twice=True)]
    done = await engine.fan_out(tasks, "cheap")
    if code:
        text = "\n".join(r.text for r in done)
        return read_code(text), text
    if not job.files:
        return {"answer": last_json(done[0].text)}, done[0].text
    values = {r.id: value_of(r.text) for r in done if r.ok}
    got = {k: v.strip("*` ") if isinstance(v, str) else json.dumps(v) for k, v in values.items()}
    return got, json.dumps(values)


async def one(backend: Any, usable: set[str], arm: str, name: str, seed: str, budget: str,
              histories: Path) -> dict[str, Any]:  # fmt: skip
    job = JOBS[name](seed)
    root = Path(tempfile.mkdtemp())
    for path, text in job.files.items():
        (root / path).parent.mkdir(exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    history = History(histories / f"{arm}.db")
    engine = Engine(backend, Ledger(Decimal(budget)), Lanes(usable), Files(root), Learner(history))
    start, error, workers, got = time.monotonic(), "", [], {}
    if arm == SCRIPT:
        got, reply = await script(engine, job)
    else:
        model, solo, effort = ARMS[arm]
        chat = Chat(engine, find(model), solo=solo, run_code=True, effort=effort)
        try:
            reply = await chat.ask(job.prompt)
            got = {"answer": last_json(reply)} if name == "question" else job.read(reply)
        except (CallFailed, BudgetExceeded, ToolError) as e:
            reply, error = "", str(e)
        workers = [" > ".join(m.alias for m in r.tried) for r in chat.done.values()]
    history.close()
    right = [k for k, truth in job.items.items() if k in got and truth(got[k])]
    return {
        "version": version(), "arm": arm, "job": name, "seed": seed, "items": len(job.items),
        "right": len(right),
        "missing": len(job.items.keys() - got.keys()), "cost": float(engine.ledger.spent),
        "seconds": round(time.monotonic() - start, 1), "error": error,
        "workers": workers,
        "by_role": {f"{role} {m}": float(x.cost) for (role, m), x in engine.ledger.lines.items()},
        "wrong": {k: got.get(k, "")[:200] for k in job.items if k not in right}, "reply": reply,
    }  # fmt: skip


async def run(a: argparse.Namespace) -> None:
    backend = AnthropicBackend(api_key())
    usable = await backend.available()
    histories = Path(tempfile.mkdtemp())
    out = Path(a.out)
    spent = 0.0

    async def arm(name: str) -> None:  # one job after the other, so that the router can learn
        nonlocal spent
        for r in range(a.rounds):
            for job in a.jobs.split(","):
                if spent >= a.total:
                    print(f"{name}: stopped, the total of ${a.total} is used up", flush=True)
                    return
                row = await one(
                    backend, usable, name, job, f"{a.split}:{job}:{r}", a.budget, histories
                )
                spent += row["cost"]
                with out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                print(f"{name:<13}{job:<10}{row['right']:>3}/{row['items']:<3} ${row['cost']:.4f} "
                      f"{row['seconds']:>6}s  {len(row['workers'])} workers {row['error']}",
                      flush=True)  # fmt: skip

    await asyncio.gather(*(arm(n) for n in a.arms.split(",")))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", choices=SPLITS, default="dev")
    p.add_argument("--arms", default=",".join([*ARMS, SCRIPT]))
    p.add_argument("--jobs", default=",".join(JOBS))
    p.add_argument("--rounds", type=int, default=1)
    p.add_argument("--budget", default="0.60", help="cap in USD for each job")
    p.add_argument("--total", type=float, default=5, help="start no more jobs after this many USD")
    p.add_argument("--out", required=True)
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
