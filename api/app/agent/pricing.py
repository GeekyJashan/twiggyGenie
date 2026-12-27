"""Token accounting for the eval report (M6 asks for cost)."""

from __future__ import annotations

from dataclasses import dataclass

#: USD per million tokens, Anthropic first-party API rates.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    # ASSUMED, not confirmed: the Sonnet-class list rate. Runs on this model
    # report cost at this rate, so treat the cost column for Sonnet 4.6 as
    # approximate. An absent entry would be worse - the lookup below falls
    # back to Haiku, which would silently under-report by ~3x.
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-fable-5-1": (10.00, 50.00),
}

USD_TO_INR = 88.0


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    #: Tokens written into the cache on the first call of a turn. Billed at a
    #: premium, so leaving them out would make caching look free when it is
    #: merely cheap.
    cache_write_tokens: int = 0

    def add(self, usage) -> None:  # noqa: ANN001 - anthropic Usage object
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0
        self.cache_read_tokens += getattr(usage, "cache_read_input_tokens", 0) or 0
        self.cache_write_tokens += (
            getattr(usage, "cache_creation_input_tokens", 0) or 0
        )

    def cost_usd(self, model: str) -> float:
        rate_in, rate_out = PRICES.get(model, PRICES["claude-haiku-4-5"])
        # Cache reads cost a tenth of the input rate; the write that creates
        # the entry costs 1.25x. Counting only the reads would report caching
        # as free rather than as a trade.
        billed_input = (
            self.input_tokens
            + self.cache_read_tokens * 0.1
            + self.cache_write_tokens * 1.25
        )
        return (billed_input * rate_in + self.output_tokens * rate_out) / 1_000_000

    def to_dict(self, model: str) -> dict:
        usd = self.cost_usd(model)
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cost_usd": round(usd, 6),
            "cost_inr": round(usd * USD_TO_INR, 4),
        }
