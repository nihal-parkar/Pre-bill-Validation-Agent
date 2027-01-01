"""Evaluation metrics for validation predictions against owner-verified outcomes.

Definitions (an "issue" = a real discrepancy):
* false acceptance rate (FAR)  = missed issues / all real issues     (the costly error: an invoice with a real
  discrepancy was passed)
* false rejection rate (FRR)   = false alarms / all valid invoices
* review rate                  = share sent to a person (needs_review / hold)
Confidence calibration is reported only when calibrated confidences exist (otherwise None, never invented).
"""

from __future__ import annotations

from typing import Any, Iterable

from .store import ISSUE_DECISIONS

REVIEW_DECISIONS = {"needs_review", "hold"}


def _ratio(num: float, den: float) -> float | None:
    return round(num / den, 4) if den else None


def samples_from_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn owner-verified rows into evaluation samples (the model's prediction vs the owner's truth)."""
    return [{"predicted_issue": bool(r["predicted_codes"]) or r["predicted_decision"] in ISSUE_DECISIONS,
             "actual_issue": r["final_outcome"] == "discrepancy",
             "predicted_review": r["predicted_decision"] in REVIEW_DECISIONS,
             "predicted_codes": r["predicted_codes"], "actual_codes": r["corrected_codes"],
             "confidence": r.get("confidence")} for r in rows]


def compute_metrics(samples: list[dict[str, Any]], bins: int = 5) -> dict[str, Any]:
    tp = sum(1 for s in samples if s["predicted_issue"] and s["actual_issue"])
    fp = sum(1 for s in samples if s["predicted_issue"] and not s["actual_issue"])
    fn = sum(1 for s in samples if not s["predicted_issue"] and s["actual_issue"])
    tn = sum(1 for s in samples if not s["predicted_issue"] and not s["actual_issue"])
    precision, recall = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    f1 = round(2 * precision * recall / (precision + recall), 4) if precision and recall else (0.0 if tp == 0 and samples else None)
    per_category = {}
    for code in sorted({c for s in samples for c in s["predicted_codes"] + s["actual_codes"]}):
        ctp = sum(1 for s in samples if code in s["predicted_codes"] and code in s["actual_codes"])
        cfp = sum(1 for s in samples if code in s["predicted_codes"] and code not in s["actual_codes"])
        cfn = sum(1 for s in samples if code not in s["predicted_codes"] and code in s["actual_codes"])
        per_category[code] = {"tp": ctp, "fp": cfp, "fn": cfn, "tn": len(samples) - ctp - cfp - cfn,
                              "precision": _ratio(ctp, ctp + cfp), "recall": _ratio(ctp, ctp + cfn),
                              "false_acceptance_rate": _ratio(cfn, cfn + ctp)}
    return {"sample_size": len(samples), "confusion_matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
            "accuracy": _ratio(tp + tn, len(samples)), "precision": precision, "recall": recall, "f1": f1,
            "false_acceptance_rate": _ratio(fn, fn + tp), "false_rejection_rate": _ratio(fp, fp + tn),
            "review_rate": _ratio(sum(1 for s in samples if s["predicted_review"]), len(samples)),
            "per_category": per_category, "calibration_ece": _calibration(samples, bins)}


def _calibration(samples: list[dict[str, Any]], bins: int) -> float | None:
    """Expected calibration error over samples that carry a confidence; None when there are none."""
    scored = [s for s in samples if s.get("confidence") is not None]
    if not scored:
        return None
    error = 0.0
    for b in range(bins):
        low, high = b / bins, (b + 1) / bins
        members = [s for s in scored if low <= s["confidence"] < high or (b == bins - 1 and s["confidence"] == 1.0)]
        if members:
            accuracy = sum(1 for s in members if s["predicted_issue"] == s["actual_issue"]) / len(members)
            confidence = sum(s["confidence"] for s in members) / len(members)
            error += len(members) / len(scored) * abs(accuracy - confidence)
    return round(error, 4)
