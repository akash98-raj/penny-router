"""Turns results/*.jsonl into results/summary.md and docs/cost.svg. Costs nothing.

python -m bench.report
"""

import json
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from statistics import mean, median
from typing import Any

from .jobs import JOBS
from .live import ARMS as TASK_ARMS

ROOT = Path(__file__).parents[1]
Rows = list[dict[str, Any]]

NAMES = {
    "penny": "penny, Opus in charge",
    "penny-sonnet": "penny, Sonnet in charge",
    "opus": "Opus alone",
    "opus-low": "Opus alone, low effort",
    "sonnet": "Sonnet alone",
    "haiku": "Haiku alone",
    "script": "fixed script, Haiku twice",
}


def load(name: str) -> Rows:
    path = ROOT / "results" / name
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def table(head: Iterable[str], rows: Iterable[Iterable[object]]) -> str:
    head = list(head)
    lines = [head, ["---", *["---:"] * (len(head) - 1)], *rows]
    return "\n".join("| " + " | ".join(map(str, r)) + " |" for r in lines)


def share(rows: Rows) -> str:
    right, items = sum(r["right"] for r in rows), sum(r["items"] for r in rows)
    return f"{right}/{items}"


def per_arm(rows: Rows) -> dict[str, Rows]:
    return {a: x for a in NAMES if (x := [r for r in rows if r["arm"] == a])}


def average_cost(rows: Rows) -> float:
    """Dollars per job, each kind of job counting the same."""
    return mean(mean(r["cost"] for r in rows if r["job"] == j) for j in JOBS)


def jobs_section(rows: Rows) -> str:
    by = per_arm(rows)
    base = average_cost(by["opus"])
    total = table(
        ["", "cost per job", "vs Opus alone", "items right", "jobs fully right", "median time"],
        (
            (NAMES[a], f"${average_cost(x):.3f}", f"{average_cost(x) / base - 1:+.0%}", share(x),
             f"{sum(r['right'] == r['items'] for r in x)}/{len(x)}",
             f"{median(r['seconds'] for r in x):.0f} s")
            for a, x in by.items()
        ),
    )  # fmt: skip

    def cell(arm: str, job: str) -> str:
        x = [r for r in by[arm] if r["job"] == job]
        costs = [r["cost"] for r in x]
        spread = f" ({min(costs):.3f}-{max(costs):.3f})" if len(costs) > 1 else ""
        return f"${mean(costs):.3f}{spread}, {share(x)}"

    detail = table(["", *JOBS], ((NAMES[a], *(cell(a, j) for j in JOBS)) for a in by))
    return f"{total}\n\nAverage cost, range if run more than once, and items right:\n\n{detail}"


def tasks_section(rows: Rows) -> str:
    out = []
    for arm in TASK_ARMS:
        x = [r for r in rows if r["arm"] == arm]
        if not x:
            continue
        n = Counter(r["grade"] if r["ok"] else "gave up" for r in x)
        out.append(
            (arm, len(x), n["right"], n["format"], n["wrong"], n["gave up"],
             f"${sum(r['cost'] for r in x) / len(x):.4f}")
        )  # fmt: skip
    return table(
        ["", "tasks", "right", "right, extra text", "wrong", "gave up", "cost per task"], out
    )


def families(rows: Rows) -> str:
    names = sorted({r["family"] for r in rows})
    return table(
        ["right answers", *names],
        (
            (arm, *(
                f"{sum(r['ok'] and r['grade'] != 'wrong' for r in x)}/{len(x)}"
                for f in names
                if (x := [r for r in rows if r["arm"] == arm and r["family"] == f])
            ))
            for arm in TASK_ARMS
            if any(r["arm"] == arm for r in rows)
        ),
    )  # fmt: skip


def chart(rows: Rows) -> str:
    by = per_arm(rows)
    rounds = len({r["seed"] for r in rows}) // len(JOBS)
    runs = "1 run" if rounds == 1 else f"{rounds} runs"
    costs = {a: average_cost(x) for a, x in by.items()}
    left, width, top, step, bar = 300, 330, 78, 38, 20
    height = top + step * len(costs) + 34
    style = """
  text { font: 14px system-ui, sans-serif; fill: #191919 }
  .title { font-size: 17px; font-weight: 600 } .soft { fill: #666666; font-size: 12.5px }
  .bg { fill: #ffffff } .axis { stroke: #e7e7e7 } .ours { fill: #257de0 } .other { fill: #b4b4b4 }
"""
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 {height}" role="img" '
        f'aria-label="Average cost per job and share of right items for {len(costs)} setups">',
        f"<style>{style}</style>",
        f'<rect class="bg" width="760" height="{height}"/>',
        '<text class="title" x="16" y="28">Average cost of a job, in US dollars</text>',
        f'<text class="soft" x="16" y="48">{len(JOBS)} kinds of job, {runs} of each, new '
        "generated data with known answers</text>",
        f'<text class="soft" x="{left - 14}" y="{top - 8}" text-anchor="end">items right</text>',
    ]
    for i, (a, cost) in enumerate(sorted(costs.items(), key=lambda x: x[1])):
        y = top + i * step
        w = max(4.0, width * cost / max(costs.values()))
        right = sum(r["right"] for r in by[a]) / sum(r["items"] for r in by[a])
        # Rounded only at the end of the bar.
        shape = f"M{left} {y}h{w - 4:.1f}q4 0 4 4v{bar - 8}q0 4 -4 4h-{w - 4:.1f}z"
        parts += [
            f'<text x="16" y="{y + 15}">{NAMES[a]}</text>',
            f'<text class="soft" x="{left - 14}" y="{y + 15}" text-anchor="end">{right:.1%}</text>',
            f'<path class="{"ours" if a.startswith("penny") else "other"}" d="{shape}"/>',
            f'<text x="{left + w + 8:.1f}" y="{y + 15}">${cost:.3f}</text>',
        ]
    parts.append(f'<path class="axis" d="M{left} {top - 6}V{height - 30}"/></svg>')
    return "\n".join(parts) + "\n"


def main() -> None:
    jobs, hard = load("jobs.jsonl"), load("hard.jsonl")
    for rows, key in ((jobs, "seed"), (hard, "id")):
        runs = Counter((r["arm"], r[key]) for r in rows)
        if rows and (max(runs.values()) > 1 or len({re.split("[:-]", k)[0] for _, k in runs}) != 1):
            raise SystemExit("the results contain repeated rows or more than one data set")
    versions = {r["version"] for r in jobs + hard}
    if len(versions) != 1:
        raise SystemExit(f"results come from different versions of the app: {versions}")
    spent = sum(r["cost"] for r in jobs + hard)
    text = f"""# Results

Made by `python -m bench.report` from the files in this folder. App version {versions.pop()},
API cost ${spent:.2f}.

## Whole jobs

{jobs_section(jobs)}
"""
    if hard:
        text += f"\n## Tasks chosen to be hard for small models\n\n{tasks_section(hard)}\n\n"
        text += f"{families(hard)}\n"
    (ROOT / "results" / "summary.md").write_text(text, encoding="utf-8", newline="\n")
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "cost.svg").write_text(chart(jobs), encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
