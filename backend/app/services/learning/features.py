"""Privacy-safe structured features for one validated invoice.

Features describe *what kind* of invoice this is (rule codes, size band, counts), never *who* it is:
no names, no addresses, no free text. They are used to find similar verified cases and to build
training data. The customer id is stored in a separate column only so retrieval can be isolated per customer.
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any

from .common import stable_hash


def amount_band(amount: Any) -> int:
    """Order of magnitude of the amount (1 = under 10, 2 = under 100 ...). Similar sizes get similar bands."""
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        return 0
    return 0 if value <= 0 else int(math.floor(math.log10(value))) + 1


def extract_features(record: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Structured features from the invoice record and the validation result."""
    variances = result.get("variances") or []
    po = record.get("po") or {}
    return {
        "rule_codes": sorted({v["code"] for v in variances if v.get("code")}),
        "severity": result.get("severity") or "none",
        "decision": result.get("decision"),
        "variance_count": len(variances),
        "line_count": len(record.get("lines") or []),
        "amount_band": amount_band(record.get("stated_total")),
        "currency": record.get("currency") or "unknown",
        "has_po": bool(po),
        "has_shipment": bool(record.get("shipment_id")),
        "acceptance_received": bool(record.get("acceptance_received")),
        "freight_included_in_contract": bool(po.get("freight_included")),
    }


def feature_hash(features: dict[str, Any]) -> str:
    return stable_hash(features)


def similarity(a: dict[str, Any], b: dict[str, Any]) -> float:
    """0..1 similarity of two feature sets: shared rule codes matter most, then severity and size."""
    codes_a, codes_b = set(a.get("rule_codes", [])), set(b.get("rule_codes", []))
    union = codes_a | codes_b
    code_score = (len(codes_a & codes_b) / len(union)) if union else 1.0
    severity_score = 1.0 if a.get("severity") == b.get("severity") else 0.0
    band_score = max(0.0, 1.0 - abs(a.get("amount_band", 0) - b.get("amount_band", 0)) / 3)
    return round(0.7 * code_score + 0.15 * severity_score + 0.15 * band_score, 4)
