"""Helps the coordinator choose models, and keeps learning from every checked task.

The coordinator decides which tier a task needs. This module does two things with experience:
it gives the coordinator a track record to decide by, and it corrects a choice that the record
clearly contradicts, in either direction.

For each model it estimates how often answers pass, separately for first tries, for repairs of its
own rejected answer, and for tasks taken over from a weaker model (those are harder than average).
It compares whole routes: the price of a try plus, if it fails, the price of what follows.

Moving work to a cheaper model than asked needs proof that its answers are right: tests that ran,
two attempts that agreed, or the user's approval. A passed form check, such as valid JSON, is no
proof. The task itself must be verified in one of these ways too, or a wrong answer would go
unnoticed. To collect proof, some of these tasks try one tier lower first; if that fails, the task
goes on as asked, so a trial costs little. Dearer models are never tried just to learn.

Learning never ends: newer results count more than old ones, and unused results fade. A model that
was written off becomes uncertain again after a while and gets new trials.

An answer that nobody checked or judged teaches nothing.
"""

import random
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass

from .catalog import MODELS, TIERS, Model, find
from .checks import PROOF
from .history import APPROVED, FAILED, KINDS, PASSED, REJECTED, UNCHECKED, History, Row

FIRST, REPAIR, TAKEOVER = "first", "repair", "takeover"
ANY, PROVEN = "any", "proven"  # all checked results, and those that prove something
HALF_LIFE = 200  # results of the same kind of work after which an old one counts half
TRUST = 4.0  # how many results the more general estimate is worth
REPAIRS = 0.15  # starting guess: share of rejected answers a model can repair itself
SURE = 0.9  # how certain it must be before it corrects the coordinator
ENOUGH = 5  # real results of this kind of work that a correction needs
TRIALS = 0.2  # share of tasks that try a cheaper model first while there are fewer results
DRAWS = 300
GIVE_UP = 0.15  # USD: what a task that every model fails costs the coordinator, a rough figure
TYPICAL_TOKENS = 1_500  # output tokens per try, before there is any data

_START = {"light": 0.75, "standard": 0.85, "strong": 0.92, "top": 0.95}


FADE = 0.5 ** (1 / HALF_LIFE)


class _Clock:
    """Counts the results of one kind of work, whichever model produced them."""

    def __init__(self) -> None:
        self.now = 0


class _Cell:
    """Results of one model. They fade as the clock runs, also while the model is not used, so a
    model that was written off is eventually uncertain enough to be tried again."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.at = 0
        self.passes = self.tries = self.cost = 0.0
        self.count = 0

    def fade(self) -> None:
        weight = FADE ** (self.clock.now - self.at)
        self.passes, self.tries, self.cost = (
            weight * self.passes, weight * self.tries, weight * self.cost
        )  # fmt: skip
        self.at = self.clock.now

    def add(self, ok: bool, cost: float) -> None:
        self.fade()
        self.passes += ok
        self.tries += 1
        self.cost += cost
        self.count += 1

    def take_back(self, at: int) -> None:
        """Turn a pass recorded at that time into a failure."""
        self.fade()
        self.passes = max(0.0, self.passes - FADE ** (self.clock.now - at))


@dataclass
class _Seen:
    row: Row
    passes: dict[str, list[tuple[_Cell, int]]]  # where it was counted as a pass


@dataclass(frozen=True)
class Step:
    model: Model | None
    step: str


class Learner:
    def __init__(self, history: History, seed: int | None = None) -> None:
        self.history = history
        self._random = random.Random(seed)
        self._unsaved = 0  # negative ids for results that could not be stored
        self._cells: dict[tuple[str, ...], _Cell] = {}
        self._clocks: dict[tuple[str, ...], _Clock] = defaultdict(_Clock)
        self._seen: dict[int, _Seen] = {}  # results of this session, which can still be judged
        for row in history.rows():
            self._learn(row)

    # Recording

    def record(self, row: Row) -> int:
        try:
            id = self.history.add(row)
        except sqlite3.Error:  # locked by another session or disk full: not worth losing an answer
            self._unsaved -= 1
            id = self._unsaved
        self._seen[id] = self._learn(row)
        return id

    def judge(self, id: int, good: bool) -> None:
        """The user or the coordinator found an accepted answer right or wrong."""
        with suppress(sqlite3.Error):  # another session is writing: learn from it here anyway
            self.history.judge(id, good)
        seen = self._seen.get(id)
        if not seen or seen.row.outcome == FAILED:
            return
        for space in (ANY, PROVEN):
            if space not in seen.passes:
                seen.passes[space] = self._count(space, seen.row, good) if good else []
                if not good:
                    self._count(space, seen.row, False)
            elif not good:
                for cell, at in seen.passes[space]:
                    cell.take_back(at)
                seen.passes[space] = []

    def _learn(self, row: Row) -> "_Seen":
        seen = _Seen(row, {})
        judged = row.outcome in (APPROVED, REJECTED)
        if row.checked_by == "probe" or row.outcome == UNCHECKED:
            return seen
        ok = row.outcome in (PASSED, APPROVED)
        for space in (ANY, PROVEN) if judged or row.checked_by in PROOF else (ANY,):
            places = self._count(space, row, ok)
            if ok:
                seen.passes[space] = places
        return seen

    def _count(self, space: str, row: Row, ok: bool) -> "list[tuple[_Cell, int]]":
        places = []
        for key in self._path(space, row.model, row.step, row.kind, row.asked):
            clock = self._clocks[(space, *key[3:])]  # shared by all models and steps
            clock.now += 1
            cell = self._cells.setdefault(key, _Cell(clock))
            cell.add(ok, row.cost)
            places.append((cell, clock.now))
        return places

    @staticmethod
    def _path(space: str, model: str, step: str, kind: str, asked: str) -> list[tuple[str, ...]]:
        """From general to specific. `asked` is the tier the coordinator expected to need."""
        full = (space, model, step, kind, asked)
        return [full[:3], full[:4], full]

    # Estimating

    def estimate(
        self, model: Model, step: str, kind: str, asked: str, space: str = ANY
    ) -> tuple[float, float, float]:
        """(pass rate, how many results that rate is worth, cost of one try)."""
        if step == FIRST and (space, model.id, TAKEOVER) in self._cells:
            # What it did with tasks that others failed is a careful guess for first tries.
            rate, _, price = self.estimate(model, TAKEOVER, kind, asked, space)
        else:
            rate = REPAIRS if step == REPAIR else _START[model.tier]
            price = float(model.price_out) * TYPICAL_TOKENS / 1e6
        worth = TRUST
        for cell in self._path(space, model.id, step, kind, asked):
            if seen := self._cells.get(cell):
                seen.fade()
                worth = TRUST + seen.tries
                rate = (TRUST * rate + seen.passes) / worth
                price = (TRUST * price + seen.cost) / worth
            else:
                worth = TRUST
        return rate, worth, price

    # Choosing

    @staticmethod
    def _pool(models: Iterable[Model]) -> list[Model]:
        """The cheapest model of each tier, the newest if several cost the same. The others get
        work when that one is busy."""
        models = sorted(models, key=lambda m: m.price_out)
        tiers = TIERS[: TIERS.index("top")]
        return [m for t in tiers for m in [m for m in models if m.tier == t][:1]]

    def _routes(self, pool: list[Model], kind: str, asked: str) -> dict[str, tuple[float, Model]]:
        """For each tier: the cheapest expected way to finish a task that a weaker model failed,
        using this tier or a higher one."""
        best: dict[str, tuple[float, Model]] = {}
        above: tuple[float, Model] | None = None
        for tier in reversed(TIERS):
            after = above[0] if above else GIVE_UP
            for m in pool:
                if m.tier == tier:
                    value = self._value(m, TAKEOVER, kind, asked, after)
                    if above is None or value < above[0]:
                        above = (value, m)
            if above:
                best[tier] = above
        return best

    def _value(self, m: Model, step: str, kind: str, asked: str, after: float) -> float:
        rate, _, price = self.estimate(m, step, kind, asked)
        return price + (1 - rate) * after

    def _after(
        self,
        m: Model,
        kind: str,
        asked: str,
        routes: dict[str, tuple[float, Model]],
        repair: bool = True,
    ) -> tuple[float, Step | None]:
        """Cheapest continuation once `m` has failed: hand over, or let it repair its answer."""
        n = TIERS.index(m.tier) + 1
        over = routes.get(TIERS[n]) if n < len(TIERS) else None
        cost, step = (over[0], Step(over[1], TAKEOVER)) if over else (GIVE_UP, None)
        if repair and (fixed := self._value(m, REPAIR, kind, asked, cost)) < cost:
            return fixed, Step(m, REPAIR)
        return cost, step

    def ranked(self, models: Iterable[Model], kind: str, asked: str) -> list[tuple[float, Model]]:
        """Expected cost of the whole route when starting with each model, cheapest first."""
        pool = self._pool(models)
        routes = self._routes(pool, kind, asked)
        out = []
        for m in pool:
            after, _ = self._after(m, kind, asked, routes)
            out.append((self._value(m, FIRST, kind, asked, after), m))
        return sorted(out, key=lambda x: x[0])

    def _results(self, m: Model, kind: str, space: str) -> int:
        """First tries at this kind of work, old ones counted less."""
        cell = self._cells.get((space, m.id, FIRST, kind))
        if not cell:
            return 0
        cell.fade()
        return round(cell.tries)

    def first(self, models: Iterable[Model], kind: str, asked: str, verified: bool) -> Model | None:
        """The model to start with: the coordinator's choice unless experience says otherwise.
        None if there is no model of the tier asked for. `verified`: the content of this answer
        will be checked, not only its form."""
        pool = self._pool(models)
        usual = next((m for m in pool if m.tier == asked), None)
        if not usual:
            return None
        if not verified:  # never lower than asked, and nothing to learn from a trial
            pool = pool[pool.index(usual) :]
        start = usual
        for cost, best in self.ranked(pool, kind, asked):
            if best == usual or self._sure(best, usual, cost, pool, kind, asked):
                start = best
                break
        below = pool[: pool.index(start)][-1:] if verified else []  # one step down
        if (
            below
            and self._results(below[0], kind, PROVEN) < ENOUGH
            and self._random.random() < TRIALS
        ):
            return below[0]
        return start

    def _sure(
        self, best: Model, usual: Model, cost: float, pool: list[Model], kind: str, asked: str
    ) -> bool:
        """Whether starting with `best` is almost certainly cheaper than starting with `usual`.

        The uncertain part is the pass rate of the cheaper of the two: high enough to be worth a
        try, or so low that it should be skipped?
        """
        down = best.price_out < usual.price_out
        tested, space = (best, PROVEN) if down else (usual, ANY)
        if self._results(tested, kind, space) < ENOUGH:
            return False
        routes = self._routes(pool, kind, asked)
        # Hoping that a model repairs its own answers is no reason to start with it.
        after, _ = self._after(tested, kind, asked, routes, repair=not down)
        rate, worth, price = self.estimate(tested, FIRST, kind, asked, space)
        if down:
            after_usual, _ = self._after(usual, kind, asked, routes)
            cost = self._value(usual, FIRST, kind, asked, after_usual)
        limit = 1 - (cost - price) / after  # at this pass rate both cost the same
        draws = [self._random.betavariate(rate * worth, (1 - rate) * worth) for _ in range(DRAWS)]
        return sum((x > limit) == down for x in draws) >= SURE * DRAWS

    def next(
        self, models: Iterable[Model], failed: Model, step: str, kind: str, asked: str
    ) -> Step | None:
        """What to do after a rejected answer. A model gets one chance to repair its own."""
        routes = self._routes(self._pool(models), kind, asked)
        return self._after(failed, kind, asked, routes, repair=step != REPAIR)[1]

    # Reporting

    def record_text(self) -> str:
        """What the coordinator is told: short, as it pays for reading it."""
        kinds: dict[str, list[str]] = defaultdict(list)
        for m in self._pool(MODELS):
            for kind in KINDS:
                cell = self._cells.get((PROVEN, m.id, FIRST, kind))
                if cell and self._results(m, kind, PROVEN) >= ENOUGH:
                    share, cost = cell.passes / cell.tries, cell.cost / cell.tries
                    kinds[kind].append(f"{m.tier} {share:.0%} at ${cost:.4f}")
        return "; ".join(f"{k}: {', '.join(v)}" for k, v in sorted(kinds.items()))

    def summary(self) -> list[tuple[str, str, str, int, float, float]]:
        """(kind, asked, model alias, tries, pass rate, cost) of first tries, proven ones only."""
        out, known = [], {m.id for m in MODELS}
        for key, seen in self._cells.items():
            if len(key) == 5 and key[0] == PROVEN and key[2] == FIRST and key[1] in known:
                rate, cost = seen.passes / seen.tries, seen.cost / seen.tries
                out.append((key[3], key[4], find(key[1]).alias, seen.count, rate, cost))
        return sorted(out)
