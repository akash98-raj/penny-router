"""Decides how many tasks run at once on which model.

learn  the learner picks the model; a full lane overflows as in auto
       (tasks without a check follow auto)

cheap  only the cheapest model of the tier; tasks queue for it
auto   cheapest first; when its lane is full, overflow to similarly priced older models
all    rotate over every usable model, whatever the tier or price
"""

import asyncio
import time
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal

from .catalog import MODELS, Model

MODES = ("learn", "cheap", "auto", "all")


class NoModel(Exception):
    pass


class Lanes:
    """One lane per rate-limit pool, because models in a pool share their limit."""

    def __init__(
        self,
        usable: Iterable[str] | None = None,
        per_pool: int = 10,
        max_premium: Decimal = Decimal("1.5"),
    ) -> None:
        ids = None if usable is None else set(usable)
        self.models = [m for m in MODELS if ids is None or m.id in ids]
        self.per_pool = per_pool
        self.max_premium = max_premium
        self.running: Counter[str] = Counter()
        self._resting: dict[str, float] = {}
        self._turn = 0
        self._changed = asyncio.Condition()

    def candidates(self, tier: str, mode: str, pinned: Model | None = None) -> list[Model]:
        if pinned:
            found = [m for m in self.models if m.id == pinned.id]
        elif mode == "all":
            found = list(self.models)
        else:
            found = sorted((m for m in self.models if m.tier == tier), key=lambda m: m.price_out)
        if not found:
            raise NoModel(f"no usable model for {pinned.alias if pinned else tier}")
        return found[:1] if mode == "cheap" else found

    def _resting_for(self, m: Model, now: float) -> float:
        return max(0.0, self._resting.get(m.pool, 0.0) - now)

    def _choose(self, options: list[Model], first: Model | None, now: float) -> Model | None:
        # A rate-limited lane does not set the price level, so dearer models may step in for it.
        awake = [m for m in options if not self._resting_for(m, now)]
        if not awake:
            return None
        ceiling = min(m.price_out for m in awake) * self.max_premium
        if first in awake:
            ceiling = max(ceiling, first.price_out)
            awake.sort(key=lambda m: m != first)
        free = [m for m in awake if m.price_out <= ceiling and self.running[m.pool] < self.per_pool]
        return free[0] if free else None

    async def acquire(
        self, tier: str, mode: str, pinned: Model | None = None, first: Model | None = None
    ) -> Model:
        """Wait for a free slot. `first` is preferred over the other models of the tier."""
        assigned: Model | None = None
        async with self._changed:
            while True:
                options = self.candidates(tier, mode, pinned)
                if mode == "all" and not pinned:
                    # Fix the choice on arrival so that every model really gets a share.
                    if assigned not in options:
                        assigned = options[self._turn % len(options)]
                        self._turn += 1
                    options = [assigned]
                now = time.monotonic()  # one reading, or a rest ending in between is missed
                model = self._choose(options, first, now)
                if model:
                    self.running[model.pool] += 1
                    return model
                rests = [r for m in options if (r := self._resting_for(m, now))]
                try:
                    await asyncio.wait_for(self._changed.wait(), min(rests) if rests else None)
                except TimeoutError:
                    continue

    async def release(self, model: Model) -> None:
        self.running[model.pool] -= 1
        await self._notify()

    async def rest(self, model: Model, seconds: float) -> None:
        until = time.monotonic() + seconds
        self._resting[model.pool] = max(until, self._resting.get(model.pool, 0.0))
        await self._notify()

    async def drop(self, model: Model) -> None:
        self.models = [m for m in self.models if m.id != model.id]
        await self._notify()

    async def _notify(self) -> None:
        async with self._changed:
            self._changed.notify_all()
