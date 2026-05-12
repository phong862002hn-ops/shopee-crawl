"""Pricing reference cho các model Claude.

Cache prices: read = 0.1×, write 5min = 1.25×, write 1h = 2× của input price.
Updated 2026-04 — kiểm tra https://docs.claude.com/pricing nếu nghi sai.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPricing:
    input_per_1m: float   # USD per 1M input tokens
    output_per_1m: float

    @property
    def cache_read_per_1m(self) -> float:
        return self.input_per_1m * 0.1

    @property
    def cache_write_5min_per_1m(self) -> float:
        return self.input_per_1m * 1.25


# Snapshot Anthropic pricing 2026-04
PRICES: dict[str, ModelPricing] = {
    "claude-opus-4-7":   ModelPricing(5.00, 25.00),
    "claude-opus-4-6":   ModelPricing(5.00, 25.00),
    "claude-sonnet-4-6": ModelPricing(3.00, 15.00),
    "claude-haiku-4-5":  ModelPricing(1.00,  5.00),
}


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
) -> float:
    """Tính chi phí USD của 1 request. Return 0.0 nếu không biết price của model."""
    p = PRICES.get(model)
    if p is None:
        return 0.0
    return (
        input_tokens          * p.input_per_1m          / 1_000_000
        + cache_read_tokens     * p.cache_read_per_1m     / 1_000_000
        + cache_creation_tokens * p.cache_write_5min_per_1m / 1_000_000
        + output_tokens         * p.output_per_1m         / 1_000_000
    )
