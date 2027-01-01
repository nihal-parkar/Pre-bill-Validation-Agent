"""Rule-improvement SUGGESTIONS from owner-verified corrections (mechanism A).

Pure calculation: reads verified rows, changes nothing. A suggestion is only a pointer for a human to review the
rule and add a regression test; no rule, threshold or prompt is ever edited or activated from here.
"""

from __future__ import annotations

import os
from collections import Counter
from typing import Any

from .store import LearningStore


def _min_evidence() -> int:
    try:
        return max(2, int(os.getenv("LEARNING_MIN_EVIDENCE", "3")))
    except ValueError:
        return 3


def suggest_rule_improvements(store: LearningStore, min_evidence: int | None = None) -> dict[str, Any]:
    """Recurring owner disagreements per rule code: false alarms (rule fired, owner says no) and misses."""
    need = min_evidence or _min_evidence()
    false_alarms: Counter[str] = Counter()
    misses: Counter[str] = Counter()
    fired: Counter[str] = Counter()
    for row in store.verified_rows():
        predicted, truth = set(row["predicted_codes"]), set(row["corrected_codes"])
        for code in predicted:
            fired[code] += 1
        for code in predicted - truth:
            false_alarms[code] += 1
        for code in truth - predicted:
            misses[code] += 1
    suggestions: list[dict[str, Any]] = []
    for kind, counter in (("review_false_alarms", false_alarms), ("review_missed_detections", misses)):
        for code, count in sorted(counter.items()):
            if count >= need:
                suggestions.append({
                    "rule_code": code, "kind": kind, "verified_cases": count, "times_rule_fired": fired[code],
                    "status": "suggestion_only",
                    "next_step": "A developer reviews the rule against these cases and adds a regression test before any change.",
                })
    return {"min_evidence": need, "suggestions": suggestions, "applied_automatically": False}
