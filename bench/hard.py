"""Long tasks that small models often get wrong. Every answer is computed, never typed in."""

import itertools
import json
import random
import string
from collections.abc import Callable

from .tasks import WORDS, BenchTask, _json_task

Made = tuple[str, dict, Callable[[str], bool], str]


def _sum(rng: random.Random) -> Made:
    rows = [(rng.choice(["in", "in", "out"]), rng.randrange(1_000, 99_999)) for _ in range(110)]
    total = sum(c if way == "in" else -c for way, c in rows)
    listing = "\n".join(f"{way} {c / 100:.2f}" for way, c in rows)
    return _json_task(
        f"Cash book, one booking per line:\n{listing}\n\nThe opening balance is 0. Add every `in` "
        'and subtract every `out`. Return only JSON with the key "balance" (number, 2 decimals).',
        {"balance": total / 100},
    )


def _count(rng: random.Random) -> Made:
    text = "".join(rng.choice(string.ascii_lowercase[:12]) for _ in range(500))
    letters = rng.sample(string.ascii_lowercase[:12], 4)
    return _json_task(
        f"How often does each of the letters {', '.join(letters)} occur in this text?\n{text}\n\n"
        f"Return only JSON with exactly the keys {', '.join(letters)} (integers).",
        {x: text.count(x) for x in letters},
    )


def _path(rng: random.Random) -> Made:
    nodes = rng.sample([w.capitalize() for w in WORDS], 16)
    roads = {}
    for a, b in itertools.pairwise(nodes):
        roads[a, b] = rng.randrange(5, 40)
    while len(roads) < 38:
        a, b = rng.sample(nodes, 2)
        if (b, a) not in roads:
            roads[a, b] = rng.randrange(5, 60)
    closed = set(rng.sample(nodes[1:-1], 2))

    def shortest(blocked: set[str]) -> int | None:
        best = {nodes[0]: 0}
        for _ in nodes:
            for (a, b), d in roads.items():
                for x, y in ((a, b), (b, a)):
                    if x in best and y not in blocked:
                        best[y] = min(best.get(y, 10**9), best[x] + d)
        return best.get(nodes[-1])

    length = shortest(closed)
    if length is None:
        return _path(rng)
    lines = [f"{a} - {b}: {d} km" for (a, b), d in roads.items()]
    rng.shuffle(lines)
    return _json_task(
        "Roads between towns, usable in both directions:\n" + "\n".join(lines) + "\n\n"
        f"The towns {' and '.join(sorted(closed))} are closed: no route may pass through them. "
        f"How long is the shortest route from {nodes[0]} to {nodes[-1]}? "
        'Return only JSON with the key "km" (integer).',
        {"km": length},
    )


def _pack(rng: random.Random) -> Made:
    items = [(w, rng.randrange(8, 60), rng.randrange(10, 99)) for w in rng.sample(WORDS, 14)]
    limit = sum(w for _, w, _ in items) * 2 // 5
    best = max(
        sum(v for _, _, v in some)
        for n in range(len(items) + 1)
        for some in itertools.combinations(items, n)
        if sum(w for _, w, _ in some) <= limit
    )
    lines = "\n".join(f"{n}: weight {w}, value {v}" for n, w, v in items)
    return _json_task(
        f"Items, each available once:\n{lines}\n\nThe total weight may be at most {limit}. What is "
        'the highest total value that can be packed? Return only JSON with the key "value" '
        "(integer).",
        {"value": best},
    )


def _rule(rng: random.Random) -> Made:
    size, steps = 40, 14
    table = {p: rng.choice("#..") if p != "..." else "." for p in map("".join, _PATTERNS)}
    row = "".join(rng.choice("#.") for _ in range(size))
    start = row
    for _ in range(steps):
        row = "".join(table[row[i - 1] + row[i] + row[(i + 1) % size]] for i in range(size))
    if row.count("#") < 5 or len(set(table.values())) < 2:
        return _rule(rng)
    rules = "\n".join(f"{p} -> {c}" for p, c in table.items())
    return _json_task(
        f"A ring of {size} cells, the last cell is next to the first. In each step every cell is "
        "replaced at the same time, depending on its left neighbour, itself and its right "
        f"neighbour:\n{rules}\n\nStart:\n{start}\n\nGive the row after {steps} steps. Return only "
        f'JSON with the key "row" (text of {size} characters).',
        {"row": row},
    )


_PATTERNS = list(itertools.product(".#", repeat=3))

HARD_FAMILIES: dict[str, tuple[str, Callable[[random.Random], Made]]] = {
    "long_sum": ("reason", _sum),
    "letter_count": ("extract", _count),
    "shortest_path": ("review", _path),
    "packing": ("other", _pack),
    "cell_rule": ("find", _rule),
}


def generate_hard(split: str, per_family: int) -> list[BenchTask]:
    """Deterministic, like generate(). Kinds differ per family so that each is learned apart."""
    return [
        BenchTask(
            f"{split}-{family}-{i}",
            family,
            kind,
            True,
            *make(random.Random(f"{split}:{family}:{i}")),
        )
        for family, (kind, make) in HARD_FAMILIES.items()
        for i in range(per_family)
    ]


if __name__ == "__main__":
    for t in generate_hard("dev", 1):
        print(t.id, len(t.prompt), t.check, t.truth(t.reference), json.loads(t.reference))
