"""Adds up what is spent, and keeps to a cap if there is one.

With a cap, every call reserves its worst-case cost first and is corrected to the real cost
afterwards.
"""

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal

from .catalog import CACHE_WRITE, MILLION, Model, Usage

MIN_OUTPUT = 1_024
NO_CAP = Decimal("Infinity")


class BudgetExceeded(Exception):
    pass


@dataclass(eq=False)
class Reservation:
    model: Model
    max_tokens: int
    amount: Decimal


@dataclass
class Line:
    calls: int = 0
    unknown: int = 0  # failed calls charged at their worst case
    usage: Usage = field(default_factory=Usage)
    cost: Decimal = Decimal(0)


def input_ceiling(model: Model, tokens: int) -> Decimal:
    """Most the input can cost: all of it written to the cache."""
    return tokens * model.price_in * CACHE_WRITE * model.factor(tokens) / MILLION


class Ledger:
    def __init__(self, cap: Decimal | None = None) -> None:
        self.cap = NO_CAP if cap is None else cap
        self.spent = Decimal(0)
        self.lines: dict[tuple[str, str], Line] = defaultdict(Line)  # (role, model id)
        self._open: set[Reservation] = set()
        self._changed = asyncio.Condition()

    @property
    def held(self) -> Decimal:
        return sum((r.amount for r in self._open), Decimal(0))

    @property
    def left(self) -> Decimal:
        return self.cap - self.spent - self.held

    async def reserve(
        self, model: Model, input_tokens: int, want: int, keep: Decimal = Decimal(0)
    ) -> Reservation:
        """Hold the worst case for one call, always leaving `keep` untouched.

        If the money is only tied up in other running calls, wait for them. If it is really
        gone, shrink the output limit to what fits, and refuse once that gets too small.
        """
        fixed = input_ceiling(model, input_tokens)
        per_token = model.price_out * model.factor(input_tokens) / MILLION
        async with self._changed:
            while True:
                room = self.left - keep - fixed
                if room >= want * per_token:
                    limit = want
                    break
                if self._open:
                    await self._changed.wait()
                    continue
                limit = int((max(room, Decimal(0)) / per_token).to_integral_value(ROUND_FLOOR))
                if limit < min(want, MIN_OUTPUT):
                    raise BudgetExceeded(
                        f"budget: ${self.spent:.4f} of ${self.cap:.2f} spent; the next "
                        f"{model.alias} call could cost more than what is left"
                    )
                break
            r = Reservation(model, limit, fixed + limit * per_token)
            self._open.add(r)
            return r

    async def settle(self, r: Reservation, role: str, usage: Usage | None) -> Decimal:
        """Replace the hold with the real cost. Unknown usage is charged at the worst case."""
        cost = r.amount if usage is None else r.model.cost(usage)
        line = self.lines[role, r.model.id]
        line.calls += 1
        line.cost += cost
        if usage is None:
            line.unknown += 1
        else:
            u = line.usage
            line.usage = Usage(
                u.input + usage.input,
                u.output + usage.output,
                u.cache_write + usage.cache_write,
                u.cache_read + usage.cache_read,
            )
        self.spent += cost
        await self._close(r)
        return cost

    async def release(self, r: Reservation) -> None:
        """The call was rejected before running, so it cost nothing."""
        await self._close(r)

    async def _close(self, r: Reservation) -> None:
        self._open.discard(r)
        async with self._changed:
            self._changed.notify_all()

    async def set_cap(self, cap: Decimal) -> None:
        self.cap = cap
        async with self._changed:
            self._changed.notify_all()
