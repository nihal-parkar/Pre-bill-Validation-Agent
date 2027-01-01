"""Turn a usage log (real provider-reported token counts) into cost and latency reports.

Everything here is an ESTIMATE from list prices in config/llm_pricing.json. Calls to a
deployment without a configured price are listed under ``unpriced`` and left out of totals.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .cost import PriceBook, PricingError, compute_cost


def summarize(records: list[dict[str, Any]], book: PriceBook, *, invoices_per_month: int | None = None) -> dict[str, Any]:
    by_model: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_task: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_reference: dict[str, float] = defaultdict(float)
    totals: dict[str, float] = defaultdict(float)
    unpriced: dict[str, str] = {}
    latencies: list[float] = []
    for row in records:
        try:
            cost = compute_cost(book.price_for(row["deployment"]), row.get("input_tokens"),
                                row.get("output_tokens"), row.get("cached_input_tokens"))
        except PricingError as error:
            unpriced[row.get("deployment", "?")] = str(error)
            continue
        latencies.append(float(row.get("latency_seconds") or 0))
        for bucket in (totals, by_model[row["deployment"]], by_task[row.get("purpose", "unspecified")]):
            bucket["calls"] += 1
            bucket["input_tokens"] += cost.uncached_input_tokens + cost.cached_input_tokens
            bucket["cached_input_tokens"] += cost.cached_input_tokens
            bucket["output_tokens"] += cost.output_tokens
            bucket["estimated_cost_usd"] += cost.total
        if row.get("attempt_number", 1) > 1:  # retries / escalations
            totals["retry_calls"] += 1
            totals["retry_cost_usd"] += cost.total
        if row.get("reference"):
            by_reference[row["reference"]] += cost.total
    calls = int(totals["calls"])
    per_invoice = (sum(by_reference.values()) / len(by_reference)) if by_reference else None
    return {
        "kind": "estimated_from_provider_reported_usage", "calls": calls, "skipped_unpriced": unpriced,
        "totals": dict(totals), "by_model": {k: dict(v) for k, v in by_model.items()},
        "by_task": {k: dict(v) for k, v in by_task.items()},
        "average_latency_seconds": (sum(latencies) / len(latencies)) if latencies else None,
        "retry_overhead_share": (totals["retry_cost_usd"] / totals["estimated_cost_usd"]) if totals["estimated_cost_usd"] else None,
        "invoices_with_reference": len(by_reference),
        "cost_per_invoice_usd": per_invoice,
        "monthly_estimate_usd": (per_invoice * invoices_per_month) if per_invoice is not None and invoices_per_month else None,
        "monthly_estimate_note": "needs --invoices-per-month and logged invoices" if not invoices_per_month else "per_invoice x volume you supplied",
    }
