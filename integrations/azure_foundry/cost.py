"""Token cost maths for LLM calls. Pure functions: no network, easy to unit-test.

Definitions (Azure OpenAI / OpenAI usage):
* ``input_tokens`` is the TOTAL prompt size and already INCLUDES the cached tokens.
* ``cached_input_tokens`` is the part of the prompt served from the provider's prompt cache.
* So:  uncached = input - cached
       cost = uncached * input_price + cached * cached_price + output * output_price
Cached tokens are therefore never counted twice. If the cached price is unknown (None) the
cached tokens are priced as normal input, which can only over-estimate, and the result says so.

Every result is an ESTIMATE from list prices. Actual billed cost comes from Azure Cost
Management and is never computed here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PRICING_FILE = Path(__file__).resolve().parents[2] / "config" / "llm_pricing.json"
TOKENS_PER_MILLION = 1_000_000


class PricingError(ValueError):
    """Pricing is missing or invalid; the caller must not invent a number."""


@dataclass(frozen=True)
class Price:
    deployment: str
    model: str
    provider: str
    input_per_million: float
    output_per_million: float
    cached_input_per_million: float | None
    source: str
    verified_on: str


@dataclass(frozen=True)
class CostBreakdown:
    uncached_input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    input_cost: float
    cached_input_cost: float
    output_cost: float
    total: float
    kind: str = "estimated"  # never "billed": real billing comes from Azure Cost Management
    assumptions: tuple[str, ...] = field(default_factory=tuple)


def _count(name: str, value: int | None) -> int:
    if value is None:
        raise PricingError(f"{name} is unknown; cost cannot be calculated")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PricingError(f"{name} must be a non-negative integer")
    return value


def compute_cost(price: Price, input_tokens: int | None, output_tokens: int | None,
                 cached_input_tokens: int | None = 0) -> CostBreakdown:
    """Estimated cost of ONE call. Raises PricingError for unknown or impossible token counts."""
    total_in = _count("input_tokens", input_tokens)
    out = _count("output_tokens", output_tokens)
    cached = _count("cached_input_tokens", cached_input_tokens or 0)
    if cached > total_in:
        raise PricingError("cached_input_tokens cannot exceed input_tokens")
    uncached = total_in - cached
    assumptions = []
    cached_rate = price.cached_input_per_million
    if cached and cached_rate is None:
        cached_rate = price.input_per_million
        assumptions.append("cached price unknown: cached tokens priced as normal input (upper bound)")
    input_cost = uncached / TOKENS_PER_MILLION * price.input_per_million
    cached_cost = cached / TOKENS_PER_MILLION * (cached_rate or 0.0)
    output_cost = out / TOKENS_PER_MILLION * price.output_per_million
    return CostBreakdown(uncached, cached, out, input_cost, cached_cost, output_cost,
                         input_cost + cached_cost + output_cost, "estimated", tuple(assumptions))


class PriceBook:
    """Prices loaded from config/llm_pricing.json (or a path you pass in)."""

    def __init__(self, data: dict[str, Any]):
        self.currency = data.get("currency", "USD")
        self.inr_per_usd = float((data.get("inr_per_usd") or {}).get("value") or 0) or None
        self._deployments = data.get("deployments") or {}

    @classmethod
    def load(cls, path: Path | str | None = None) -> "PriceBook":
        target = Path(path) if path else PRICING_FILE
        try:
            return cls(json.loads(target.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as error:
            raise PricingError(f"pricing file {target.name} could not be read: {type(error).__name__}") from error

    def price_for(self, deployment: str) -> Price:
        entry = self._deployments.get(deployment)
        if not entry:
            raise PricingError(f"no price configured for deployment '{deployment}'")
        for key in ("input_per_million", "output_per_million", "source", "verified_on"):
            if entry.get(key) in (None, ""):
                raise PricingError(f"pricing for '{deployment}' is missing '{key}'")
        cached = entry.get("cached_input_per_million")
        return Price(deployment, entry.get("model", deployment), entry.get("provider", "unknown"),
                     float(entry["input_per_million"]), float(entry["output_per_million"]),
                     None if cached is None else float(cached), entry["source"], entry["verified_on"])

    def to_inr(self, usd: float) -> float | None:
        return None if self.inr_per_usd is None else usd * self.inr_per_usd


def estimate_tokens_from_text(text: str) -> int:
    """Rough size only (about 4 characters per token). Used when real usage is unavailable and
    always labelled as an estimate in reports; never mixed with provider-reported numbers."""
    return max(1, (len(text) + 3) // 4) if text else 0
