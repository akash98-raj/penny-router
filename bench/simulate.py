"""Does the router learn? A simulation with made-up models whose true ability is known.

This tests the learning rule only. The abilities below are invented, so the numbers say nothing
about real models. Halfway through, the cheapest model gets worse at one kind of task. It runs an
easy world, where the cheapest model can do nearly everything, and a hard one, where it cannot.

The settings in learn.py were tuned on worlds 100 to 115. The default worlds were not used for it.

    python -m bench.simulate [--seeds 24] [--tasks 2000] [--first-seed 5000]
"""

import argparse
import math
import random
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from statistics import mean, stdev

from penny_router.catalog import MODELS, Model, find
from penny_router.engine import tier_above
from penny_router.history import FAILED, PASSED, History, Row
from penny_router.learn import FIRST, GIVE_UP, REPAIR, TAKEOVER, Learner, Step

POOL = [m for m in MODELS if m.tier != "top"]
# kind: (how hard it is on average, tier the coordinator asks for, output tokens)
KINDS = {
    "extract": (-2.0, "light", 800),
    "classify": (-1.0, "light", 300),
    "find": (0.5, "light", 1500),
    "write_code": (-1.0, "standard", 1500),
    "reason": (1.8, "standard", 2500),
    "review": (2.6, "strong", 2500),
}
SKILL = {"light": 0.8, "standard": 2.4, "strong": 3.8}
BLOCKS = 10


class World:
    def __init__(self, seed: int, tasks: int, harder: float = 0.0) -> None:
        self.random = random.Random(seed)
        self.seed = seed
        self.only: str | None = None
        self.tasks = tasks
        self.harder = harder
        self.n = 0
        # Older models are a little weaker; each model has its own strengths.
        self.skill = {
            (m.id, k): SKILL[m.tier] - 0.15 * i + self.random.gauss(0, 0.4)
            for i, m in enumerate(POOL)
            for k in KINDS
        }

    def next_task(self) -> tuple[str, float]:
        self.n += 1
        kind = self.only or self.random.choice(list(KINDS))
        return kind, self.random.gauss(KINDS[kind][0] + self.harder, 1.0)

    def attempt(self, m: Model, step: str, kind: str, hard: float) -> tuple[bool, float]:
        skill = self.skill[m.id, kind]
        if self.n > self.tasks / 2 and m.alias == "haiku" and kind == "extract":
            skill -= 4.0
        if step == REPAIR:
            skill -= 0.7  # a model that just failed is less likely to get it right
        passed = self.random.random() < 1 / (1 + math.exp(-2 * (skill - hard)))
        tokens = KINDS[kind][2] * self.random.lognormvariate(0, 0.3)
        return passed, float(m.price_out) * tokens / 1e6 * (1.3 if step == REPAIR else 1)


def fixed(start: Callable[[str], str]) -> Callable[[World], list[float]]:
    """Start on a fixed model per kind, then move up one tier after each failure."""

    def run(world: World) -> list[float]:
        costs = []
        for _ in range(world.tasks):
            kind, hard = world.next_task()
            m, step, total = find(start(kind)), FIRST, 0.0
            while True:
                ok, cost = world.attempt(m, step, kind, hard)
                total += cost
                above = tier_above(m, POOL)
                if ok or not above:
                    costs.append(total + (0 if ok else GIVE_UP))
                    break
                m, step = next(x for x in POOL if x.tier == above), TAKEOVER
        return costs

    return run


def learned(world: World) -> list[float]:
    learner = Learner(History(), seed=world.random.randrange(2**32))
    costs = []
    for _ in range(world.tasks):
        kind, hard = world.next_task()
        asked = KINDS[kind][1]
        step: Step | None = Step(learner.first(POOL, kind, asked, True), FIRST)
        total, ok = 0.0, False
        while step and step.model and not ok:
            ok, cost = world.attempt(step.model, step.step, kind, hard)
            total += cost
            learner.record(Row(kind, step.model.id, "python", PASSED if ok else FAILED, cost, 0,
                               0, step.step, asked))  # fmt: skip
            if not ok:
                step = learner.next(POOL, step.model, step.step, kind, asked)
        costs.append(total + (0 if ok else GIVE_UP))
    return costs


def hindsight(world: World) -> list[float]:
    """The best fixed first model per kind, picked with knowledge that nobody has in advance."""
    choice = {}
    for kind in KINDS:
        costs = {}
        for alias in ("haiku", "sonnet", "opus"):
            trial = World(world.seed, world.tasks, world.harder)
            trial.only = kind
            costs[alias] = mean(fixed(lambda k, a=alias: a)(trial))
        choice[kind] = min(costs, key=lambda a: costs[a])
    return fixed(lambda k: choice[k])(world)


CHEAPEST = {"light": "haiku", "standard": "sonnet", "strong": "opus"}
POLICIES: dict[str, Callable[[World], list[float]]] = {
    "learned": learned,
    "coordinator's tier": fixed(lambda k: CHEAPEST[KINDS[k][1]]),
    "always haiku first": fixed(lambda k: "haiku"),
    "always sonnet first": fixed(lambda k: "sonnet"),
    "always opus": fixed(lambda k: "opus"),
    "best per kind (hindsight)": hindsight,
}


def one(job: tuple[str, int, int, float]) -> list[float]:
    name, seed, tasks, harder = job
    costs = POLICIES[name](World(seed, tasks, harder))
    size = tasks // BLOCKS
    return [mean(costs[i * size : (i + 1) * size]) for i in range(BLOCKS)]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seeds", type=int, default=24)
    p.add_argument("--tasks", type=int, default=2000)
    p.add_argument("--first-seed", type=int, default=5000)
    a = p.parse_args()
    seeds = range(a.first_seed, a.first_seed + a.seeds)
    worlds = {"easy": 0.0, "hard": 2.0}
    jobs = [(n, s, a.tasks, h) for h in worlds.values() for n in POLICIES for s in seeds]
    with ProcessPoolExecutor(4) as pool:
        results = dict(zip(jobs, pool.map(one, jobs, chunksize=4), strict=True))
    print(f"SIMULATED. Average cost per task in cents, incl. {GIVE_UP * 100:.0f} for a task that "
          f"no model solved. {a.seeds} worlds, {a.tasks} tasks each.")  # fmt: skip
    for world, h in worlds.items():
        head = "".join(f"{(i + 1) * a.tasks // BLOCKS:>7}" for i in range(BLOCKS))
        print(
            f"\n{world + ' world, up to task':<27}{head}{'all':>7}  vs learned (all | last fifth)"
        )
        base = [results["learned", s, a.tasks, h] for s in seeds]
        for name in POLICIES:
            rows = [results[name, s, a.tasks, h] for s in seeds]
            blocks = "".join(f"{100 * mean(r[i] for r in rows):>7.2f}" for i in range(BLOCKS))
            line = f"{name:<27}{blocks}{100 * mean(mean(r) for r in rows):>7.2f}"
            if name != "learned":
                for part in (slice(None), slice(-BLOCKS // 5, None)):
                    d = [100 * (mean(r[part]) - mean(b[part]))
                         for r, b in zip(rows, base, strict=True)]  # fmt: skip
                    line += f"  {mean(d):+.2f} +/- {2 * stdev(d) / math.sqrt(len(d)):.2f}"
            print(line)


if __name__ == "__main__":
    main()
