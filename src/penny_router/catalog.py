"""Models, prices and rate-limit pools.

Source: the pricing, rate-limit, effort and deprecation pages on platform.claude.com,
read 2026-12-30.
Prices are USD per million tokens. Models in the same pool share one rate limit.
"""

from dataclasses import dataclass
from decimal import Decimal

TIERS = ("light", "standard", "strong", "top")
MILLION = Decimal(1_000_000)
CACHE_WRITE = Decimal("1.25")  # 5-minute cache


@dataclass(frozen=True)
class Usage:
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0

    @property
    def prompt(self) -> int:
        return self.input + self.cache_write + self.cache_read


@dataclass(frozen=True)
class Model:
    id: str
    alias: str
    tier: str
    pool: str
    price_in: Decimal
    price_out: Decimal
    cache_read: Decimal  # multiple of price_in
    context: int = 1_000_000
    max_output: int = 128_000
    effort: bool = True
    long_prompt: int | None = None  # prompts above this many tokens cost long_factor times more
    long_factor: int = 1
    retires: str | None = None

    def factor(self, prompt_tokens: int) -> int:
        return self.long_factor if self.long_prompt and prompt_tokens > self.long_prompt else 1

    def cost(self, u: Usage) -> Decimal:
        inputs = u.input + u.cache_write * CACHE_WRITE + u.cache_read * self.cache_read
        total = inputs * self.price_in + u.output * self.price_out
        return total * self.factor(u.prompt) / MILLION


def _m(id, alias, tier, pool, price_in, price_out, cache="0.1", **kw) -> Model:
    return Model(id, alias, tier, pool, Decimal(price_in), Decimal(price_out), Decimal(cache), **kw)


_SMALL = {"context": 200_000, "max_output": 64_000}

# Newest first within a tier. Models limited to approved organisations are left out.
MODELS: tuple[Model, ...] = (
    _m(
        "claude-haiku-5-5",
        "haiku",
        "light",
        "haiku-5.5",
        "0.10",
        "0.50",
        long_prompt=100_000,
        long_factor=5,
    ),
    _m("claude-haiku-4-5", "haiku-4.5", "light", "haiku-4.5", "1", "5", effort=False, **_SMALL),
    _m("claude-sonnet-5-6", "sonnet", "standard", "sonnet-5.5+", "2", "10", "0.05"),
    _m("claude-sonnet-5-5", "sonnet-5.5", "standard", "sonnet-5.5+", "2", "10", "0.05"),
    _m("claude-sonnet-5", "sonnet-5", "standard", "sonnet-5", "2", "10"),
    _m("claude-sonnet-4-6", "sonnet-4.6", "standard", "sonnet-4.6", "3", "15"),
    _m("claude-opus-5-6", "opus", "strong", "opus-5.5+", "4", "20", "0.05"),
    _m("claude-opus-5-5", "opus-5.5", "strong", "opus-5.5+", "4", "20", "0.05"),
    _m("claude-opus-5", "opus-5", "strong", "opus-5", "5", "25"),
    _m("claude-opus-4-8", "opus-4.8", "strong", "opus-4.x", "5", "25"),
    _m("claude-opus-4-7", "opus-4.7", "strong", "opus-4.x", "5", "25"),
    _m("claude-opus-4-6", "opus-4.6", "strong", "opus-4.x", "5", "25"),
    _m(
        "claude-opus-4-5",
        "opus-4.5",
        "strong",
        "opus-4.x",
        "5",
        "25",
        retires="2027-01-22",
        **_SMALL,
    ),
    _m("claude-fable-5-2", "fable", "top", "fable-5.2", "8", "40", "0.025"),
    _m("claude-fable-5-1", "fable-5.1", "top", "fable-5.x", "10", "50", "0.025"),
    _m("claude-fable-5", "fable-5", "top", "fable-5.x", "10", "50"),
)


def find(name: str) -> Model:
    for m in MODELS:
        if name in (m.id, m.alias):
            return m
    raise KeyError(f"unknown model '{name}'. Known: {', '.join(m.alias for m in MODELS)}")
