"""Retrieve a few similar, owner-verified past cases for the model to use as SUPPORTING evidence.

Safety rules (each one is covered by a test):
* Only labels with verification_status = owner_verified (revoked labels are excluded).
* Only cases of the SAME customer as the invoice being validated (no cross-customer leakage), and only when the
  caller is authorised for that customer.
* The invoice itself is never returned as its own precedent.
* Small by design: at most LEARNING_RAG_MAX_CASES cases and LEARNING_RAG_MAX_CHARS characters.
* Free-text notes that look like instructions are dropped (untrusted text), the rest is trimmed.
* Cases carry the label "supporting_reference_only": current invoice evidence always wins.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Collection

from agents.guardrails import scan_record

from . import features as feat
from .common import stable_hash
from .store import LearningStore

logger = logging.getLogger("billguard.learning.retrieval")
NOTE_LIMIT = 120


def _int_env(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except ValueError:
        logger.warning("Ignoring invalid %s; using %s", name, default)
        return default
    return value if value > 0 else default


class HistoricalCaseRetriever:
    def __init__(self, store: LearningStore, *, max_cases: int | None = None, max_chars: int | None = None,
                 min_similarity: float = 0.5):
        self.store = store
        self.max_cases = max_cases or _int_env("LEARNING_RAG_MAX_CASES", 3)
        self.max_chars = max_chars or _int_env("LEARNING_RAG_MAX_CHARS", 1200)
        self.min_similarity = min_similarity
        self._cache: dict[str, list[dict[str, Any]]] = {}
        self.lookups = 0  # how many times the database was actually searched (cache hits do not count)

    def retrieve(self, record: dict[str, Any], result: dict[str, Any], *,
                 authorized_customers: Collection[str] | None = None) -> list[dict[str, Any]]:
        """Similar verified cases for this invoice (same customer only). Cached per exact evidence."""
        customer_id = record.get("customer_id")
        if not customer_id:
            return []
        if authorized_customers is not None and customer_id not in authorized_customers:
            return []  # the caller may not see this customer's history at all
        key = stable_hash([LearningStore.evidence_hash(record), len(result.get("variances", [])), self.max_cases, self.max_chars])
        if key in self._cache:  # no repeated retrieval for the same evidence
            return self._cache[key]
        self.lookups += 1
        target = feat.extract_features(record, result)
        scored = []
        for row in self.store.verified_rows(customer_id=customer_id):  # same customer only, owner_verified only
            if row["customer_id"] != customer_id or row["invoice_id"] == record.get("invoice_id"):
                continue
            score = feat.similarity(target, row["features"])
            if score >= self.min_similarity:
                scored.append((score, row))
        scored.sort(key=lambda item: (-item[0], item[1]["invoice_feedback_id"]))
        cases = self._fit([self._compact(score, row) for score, row in scored[: self.max_cases]])
        self._cache[key] = cases
        return cases

    @staticmethod
    def _compact(score: float, row: dict[str, Any]) -> dict[str, Any]:
        note = (row.get("explanation") or "")[:NOTE_LIMIT]
        if note and scan_record({"note": note}):  # looks like an instruction: untrusted, drop it
            note = ""
        return {"kind": "verified_historical_case", "case_ref": row["invoice_feedback_id"], "similarity": score,
                "owner_decision": row["owner_decision"], "final_outcome": row["final_outcome"],
                "verified_discrepancy_codes": row["corrected_codes"], "owner_note": note,
                "trust": "supporting_reference_only"}

    def _fit(self, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep the context small: drop notes first, then the least similar cases."""
        def size(items: list[dict[str, Any]]) -> int:
            return sum(len(str(c)) for c in items)
        if size(cases) > self.max_chars:
            cases = [{**c, "owner_note": ""} for c in cases]
        while cases and size(cases) > self.max_chars:
            cases = cases[:-1]
        return cases

    @staticmethod
    def case_refs(cases: list[dict[str, Any]]) -> list[str]:
        return [c["case_ref"] for c in cases]
