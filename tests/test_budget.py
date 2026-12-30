import asyncio
from decimal import Decimal as D

import pytest
from conftest import FakeBackend, say

from penny_router.budget import BudgetExceeded, Ledger
from penny_router.catalog import MODELS, Usage, find
from penny_router.engine import Task

run = asyncio.run


def test_cost_by_hand():
    # 1000 in at $4, 1000 written at $5, 10000 read at $0.20, 500 out at $20 (per million)
    assert find("opus").cost(Usage(1000, 500, 1000, 10_000)) == D("0.021")


def test_long_haiku_prompts_cost_five_times_more():
    h = find("haiku")
    assert h.cost(Usage(100_000, 1000)) == D("0.0105")
    assert h.cost(Usage(100_001, 1000)) == D("100001") * D("0.5") / 10**6 + D("0.0025")
    assert h.cost(Usage(1, 0, 0, 100_000)) == (1 + 100_000 * D("0.1")) * D("0.5") / 10**6


def test_catalog_is_consistent():
    assert len({m.id for m in MODELS}) == len({m.alias for m in MODELS}) == len(MODELS)
    with pytest.raises(KeyError, match="unknown model"):
        find("gpt")


def test_settle_replaces_hold_with_real_cost():
    async def go():
        led = Ledger(D(1))
        r = await led.reserve(find("opus"), 1000, 8000)
        assert led.held == D("0.165")
        assert await led.settle(r, "worker", Usage(1000, 100)) == D("0.006")
        assert (led.held, led.spent, led.left) == (0, D("0.006"), D("0.994"))

    run(go())


def test_unknown_usage_is_charged_at_worst_case():
    async def go():
        led = Ledger(D(1))
        r = await led.reserve(find("opus"), 1000, 8000)
        await led.settle(r, "worker", None)
        assert led.spent == D("0.165")

    run(go())


def test_output_limit_shrinks_then_refuses():
    async def go():
        led = Ledger(D("0.105"))
        r = await led.reserve(find("opus"), 1000, 8000)
        assert r.max_tokens == 5000
        await led.release(r)
        led.spent = D("0.09")
        with pytest.raises(BudgetExceeded):
            await led.reserve(find("opus"), 1000, 8000)

    run(go())


def test_keep_is_never_handed_out():
    async def go():
        led = Ledger(D("0.105"))
        r = await led.reserve(find("opus"), 1000, 8000, keep=D("0.05"))
        assert r.max_tokens == 2500

    run(go())


def test_reserve_waits_for_money_held_by_others():
    async def go():
        led = Ledger(D("0.17"))
        first = await led.reserve(find("opus"), 1000, 8000)
        waiting = asyncio.create_task(led.reserve(find("opus"), 1000, 7000))
        await asyncio.sleep(0.01)
        assert not waiting.done()
        await led.settle(first, "worker", Usage(1000, 100))
        assert (await waiting).max_tokens == 7000

    run(go())


@pytest.mark.parametrize("mode", ["cheap", "auto", "all"])
@pytest.mark.parametrize("cap", ["0.03", "0.2", "1"])
def test_cap_holds_when_every_call_uses_its_maximum(make, mode, cap):
    """40 parallel tasks whose calls always cost the most they possibly could."""
    fake = FakeBackend(tokens=1000, seconds=0.001)
    fake.answer = lambda m, r: say("x", usage=Usage(0, r.max_tokens, 1100))
    engine = make(fake, cap)
    results = run(engine.fan_out([Task(str(i), "p", "standard") for i in range(40)], mode))
    assert engine.ledger.spent <= D(cap)
    assert engine.ledger.held == 0
    assert any(not r.ok and "budget" in r.why for r in results)
    assert sum(r.cost for r in results) == engine.ledger.spent
