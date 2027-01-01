"""Predictions, owner-verified outcomes and token usage (the learning database).

Key rules enforced here:
* A prediction is NEVER a label. Only ``record_owner_feedback`` creates labels, and only for a signed-in
  human owner (agents and system jobs are refused).
* Feedback must point at a prediction of the same invoice; duplicates are refused.
* Nothing in this module approves or releases an invoice or sends a message.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterable
from uuid import uuid4

from agents.prebill.rules_engine import SEVERITY
from app.database.dialect import INTEGRITY_ERRORS
from app.services.repository import Repository
from integrations.azure_foundry.cost import PriceBook, PricingError, compute_cost

from . import features as feat
from .common import (
    FINAL_OUTCOMES, MIN_EXPLANATION, OWNER_DECISIONS, LearningDuplicateError, LearningNotAllowedError,
    LearningNotFoundError, LearningValidationError, clean_text, is_agent_identity, now, prompt_version,
    rules_version, stable_hash,
)

logger = logging.getLogger("billguard.learning")
KNOWN_CODES = frozenset(SEVERITY)
ISSUE_DECISIONS = {"flag", "hold", "needs_review", "fail", "review"}


def _loads(value: str | None, default: Any) -> Any:
    return json.loads(value) if value else default


class LearningStore:
    """Reads and writes the continuous-learning tables through the project's Repository."""

    def __init__(self, repository: Repository, price_book: PriceBook | None = None):
        self.repository = repository
        self._price_book = price_book

    # ------------------------------------------------------------------ predictions
    def record_prediction(self, *, invoice_id: str, record: dict[str, Any], result: dict[str, Any], engine: str,
                          calls: Iterable[Any] = (), latency_ms: int | None = None,
                          retrieved_case_ids: Iterable[str] = (), validation_id: str | None = None,
                          deterministic_decision: str | None = None,
                          model_version_id: str | None = None) -> dict[str, Any]:
        """Store what an engine predicted for one validation, with its routing and token usage.

        Idempotent: one prediction per (invoice, validation). Returns the stored prediction.
        """
        calls = list(calls)
        with self.repository.connection() as conn:
            if validation_id is None:
                row = conn.execute("SELECT validation_id FROM validation_results WHERE invoice_id=? "
                                   "ORDER BY created_at DESC LIMIT 1", (invoice_id,)).fetchone()
                if row is None:
                    raise LearningNotFoundError("This invoice has no validation result yet.")
                validation_id = row["validation_id"]
            else:
                row = conn.execute("SELECT invoice_id FROM validation_results WHERE validation_id=?", (validation_id,)).fetchone()
                if row is None or row["invoice_id"] != invoice_id:
                    raise LearningValidationError("That validation does not belong to this invoice.")
            existing = conn.execute("SELECT prediction_id FROM invoice_model_predictions WHERE invoice_id=? AND validation_id=?",
                                    (invoice_id, validation_id)).fetchone()
            if existing:
                return self.get_prediction(existing["prediction_id"])
            deployments = sorted({c.deployment for c in calls})
            routing = {"llm_used": bool(calls), "llm_calls": len(calls), "deployments": deployments,
                       "tiers": sorted({c.tier for c in calls if c.tier}),
                       "calls": [{"tier": c.tier, "deployment": c.deployment, "attempt": c.attempt_number} for c in calls]}
            codes = sorted({v["code"] for v in result.get("variances", []) if v.get("code")})
            if deterministic_decision is None:
                deterministic_decision = result.get("decision") if engine == "rules" else self._deterministic(record)
            prediction_id, features = str(uuid4()), feat.extract_features(record, result)
            evidence_refs = [f"invoice:{invoice_id}", f"po:{record.get('po_number')}", f"shipment:{record.get('shipment_id')}",
                             f"acceptance:{record.get('acceptance_id')}"]
            conn.execute(
                """INSERT INTO invoice_model_predictions(prediction_id, invoice_id, validation_id, customer_id, engine,
                model_name, model_version_id, prompt_version, rules_version, deterministic_decision, predicted_decision,
                severity, discrepancy_codes_json, evidence_refs_json, retrieved_case_ids_json, confidence, routing_json,
                evidence_hash, latency_ms, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (prediction_id, invoice_id, validation_id, record["customer_id"], engine,
                 "rules:" + rules_version() if engine == "rules" else ",".join(deployments) or "llm:no-calls",
                 model_version_id, prompt_version() if engine == "llm" else None, rules_version(),
                 deterministic_decision, result.get("decision"), result.get("severity"), json.dumps(codes),
                 json.dumps(evidence_refs), json.dumps(sorted(retrieved_case_ids)), None, json.dumps(routing),
                 self.evidence_hash(record), latency_ms, now()))
            conn.execute("INSERT INTO invoice_learning_features(feature_id, prediction_id, invoice_id, customer_id, "
                         "features_json, feature_hash, created_at) VALUES(?,?,?,?,?,?,?)",
                         (str(uuid4()), prediction_id, invoice_id, record["customer_id"], json.dumps(features),
                          feat.feature_hash(features), now()))
            for call in calls:
                cost, source = self._cost(call)
                conn.execute(
                    """INSERT INTO invoice_token_usage(usage_id, prediction_id, invoice_id, deployment, tier, purpose,
                    attempt_number, input_tokens, cached_input_tokens, output_tokens, latency_ms, estimated_cost_usd,
                    cost_kind, pricing_source, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid4()), prediction_id, invoice_id, call.deployment, call.tier, call.purpose, call.attempt_number,
                     call.input_tokens, call.cached_input_tokens, call.output_tokens,
                     int(call.latency_seconds * 1000), cost, "estimated", source, now()))
            Repository._audit(conn, "system:learning", "prediction_recorded", "invoice", invoice_id,
                              {"prediction_id": prediction_id, "engine": engine, "llm_calls": len(calls)})
        return self.get_prediction(prediction_id)

    @staticmethod
    def evidence_hash(record: dict[str, Any]) -> str:
        """Fingerprint of the exact evidence. Same evidence + same versions = same cached answer; similar is NOT the same."""
        return stable_hash({k: v for k, v in record.items() if k != "labels"}, 24)

    @staticmethod
    def _deterministic(record: dict[str, Any]) -> str:
        from agents.prebill.rules_engine import evaluate
        return evaluate(record)["decision"]

    def _cost(self, call: Any) -> tuple[float | None, str | None]:
        """Estimated cost of one call, or (None, None) when no verified price exists (never guessed)."""
        try:
            book = self._price_book or PriceBook.load()
            price = book.price_for(call.deployment)
            return compute_cost(price, call.input_tokens, call.output_tokens, call.cached_input_tokens).total, price.source
        except PricingError:
            return None, None

    def get_prediction(self, prediction_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            row = conn.execute("SELECT * FROM invoice_model_predictions WHERE prediction_id=?", (prediction_id,)).fetchone()
        if row is None:
            raise LearningNotFoundError("Prediction not found.")
        out = dict(row)
        for key in ("discrepancy_codes_json", "evidence_refs_json", "retrieved_case_ids_json", "routing_json"):
            out[key.removesuffix("_json")] = _loads(out.pop(key), [])
        return out

    def list_predictions(self, invoice_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self.repository.connection() as conn:
            ids = [r["prediction_id"] for r in conn.execute(
                "SELECT prediction_id FROM invoice_model_predictions WHERE invoice_id=? ORDER BY created_at DESC LIMIT ?",
                (invoice_id, limit)).fetchall()]
        return [self.get_prediction(i) for i in ids]

    def find_cached_prediction(self, record: dict[str, Any], engine: str) -> dict[str, Any] | None:
        """A prior prediction for exactly this evidence, engine and versions (duplicate-request prevention)."""
        version = rules_version() if engine == "rules" else prompt_version()
        column = "rules_version" if engine == "rules" else "prompt_version"
        with self.repository.connection() as conn:
            row = conn.execute(f"SELECT prediction_id FROM invoice_model_predictions WHERE evidence_hash=? AND engine=? "
                               f"AND {column}=? AND invoice_id=? ORDER BY created_at DESC LIMIT 1",
                               (self.evidence_hash(record), engine, version, record["invoice_id"])).fetchone()
        return self.get_prediction(row["prediction_id"]) if row else None

    # ------------------------------------------------------------------ owner-verified feedback
    def record_owner_feedback(self, *, invoice_id: str, owner: str, owner_decision: str, final_outcome: str,
                              corrected_codes: list[str] | None = None, explanation: str | None = None,
                              prediction_id: str | None = None) -> dict[str, Any]:
        """Save the owner's verified answer for one prediction. The ONLY way a label is created."""
        if is_agent_identity(owner):
            raise LearningNotAllowedError("Only a signed-in human owner can verify a label.")
        if owner_decision not in OWNER_DECISIONS or final_outcome not in FINAL_OUTCOMES:
            raise LearningValidationError("owner_decision or final_outcome is not a valid value.")
        codes = sorted(set(corrected_codes or []))
        if any(c not in KNOWN_CODES for c in codes):
            raise LearningValidationError("Unknown rule code in corrected_codes.")
        if final_outcome == "valid" and codes:
            raise LearningValidationError("A valid invoice cannot list discrepancy codes.")
        if final_outcome == "discrepancy" and not codes:
            raise LearningValidationError("List the discrepancy codes that are really present.")
        explanation = clean_text(explanation)
        prediction = (self.get_prediction(prediction_id) if prediction_id
                      else next(iter(self.list_predictions(invoice_id, 1)), None))
        if prediction is None:
            raise LearningNotFoundError("This invoice has no prediction to give feedback on.")
        if prediction["invoice_id"] != invoice_id:
            raise LearningValidationError("That prediction belongs to a different invoice.")
        predicted_issue = bool(prediction["discrepancy_codes"]) or (prediction["predicted_decision"] in ISSUE_DECISIONS)
        matches = (final_outcome == "discrepancy") == predicted_issue and codes == prediction["discrepancy_codes"]
        if owner_decision == "agrees" and not matches:
            raise LearningValidationError("The answer differs from the prediction: choose 'disagrees'.")
        if owner_decision == "disagrees":
            if matches:
                raise LearningValidationError("The answer equals the prediction: choose 'agrees'.")
            if len(explanation or "") < MIN_EXPLANATION:
                raise LearningValidationError(f"Explain the correction in at least {MIN_EXPLANATION} characters.")
        feedback_id = str(uuid4())
        with self.repository.connection() as conn:
            try:
                conn.execute(
                    """INSERT INTO invoice_feedback(invoice_feedback_id, prediction_id, invoice_id, validation_id, customer_id,
                    owner, owner_decision, final_outcome, corrected_codes_json, explanation, verification_status,
                    created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (feedback_id, prediction["prediction_id"], invoice_id, prediction["validation_id"], prediction["customer_id"],
                     owner, owner_decision, final_outcome, json.dumps(codes), explanation, "owner_verified", now(), now()))
            except INTEGRITY_ERRORS as error:
                raise LearningDuplicateError("You already gave feedback for this prediction.") from error
            Repository._audit(conn, owner, "invoice_feedback_recorded", "invoice", invoice_id,
                              {"invoice_feedback_id": feedback_id, "prediction_id": prediction["prediction_id"],
                               "owner_decision": owner_decision, "final_outcome": final_outcome})  # no free text
        return self.get_feedback(feedback_id)

    def get_feedback(self, feedback_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            row = conn.execute("SELECT * FROM invoice_feedback WHERE invoice_feedback_id=?", (feedback_id,)).fetchone()
        if row is None:
            raise LearningNotFoundError("Feedback not found.")
        out = dict(row)
        out["corrected_codes"] = _loads(out.pop("corrected_codes_json"), [])
        return out

    def revoke_feedback(self, feedback_id: str, owner: str) -> dict[str, Any]:
        """Withdraw a label (it stays in history, but is never used for retrieval or training again)."""
        if is_agent_identity(owner):
            raise LearningNotAllowedError("Only a signed-in human owner can revoke a label.")
        self.get_feedback(feedback_id)
        with self.repository.connection() as conn:
            conn.execute("UPDATE invoice_feedback SET verification_status='revoked', updated_at=? WHERE invoice_feedback_id=?",
                         (now(), feedback_id))
            Repository._audit(conn, owner, "invoice_feedback_revoked", "invoice_feedback", feedback_id, {})
        return self.get_feedback(feedback_id)

    def verified_rows(self, customer_id: str | None = None) -> list[dict[str, Any]]:
        """Owner-verified (not revoked) feedback joined to its prediction features. The only trusted label source."""
        query = ("SELECT f.invoice_feedback_id, f.invoice_id, f.customer_id, f.owner_decision, f.final_outcome, "
                 "f.corrected_codes_json, f.explanation, f.prediction_id, p.discrepancy_codes_json, p.predicted_decision, "
                 "p.engine, p.model_name, l.features_json, l.feature_hash FROM invoice_feedback f "
                 "JOIN invoice_model_predictions p ON p.prediction_id=f.prediction_id "
                 "JOIN invoice_learning_features l ON l.prediction_id=f.prediction_id "
                 "WHERE f.verification_status='owner_verified'")
        params: list[Any] = []
        if customer_id is not None:
            query += " AND f.customer_id=?"
            params.append(customer_id)
        with self.repository.connection() as conn:
            rows = [dict(r) for r in conn.execute(query + " ORDER BY f.created_at, f.invoice_feedback_id", params).fetchall()]
        for row in rows:
            row["features"] = _loads(row.pop("features_json"), {})
            row["corrected_codes"] = _loads(row.pop("corrected_codes_json"), [])
            row["predicted_codes"] = _loads(row.pop("discrepancy_codes_json"), [])
        return rows

    # ------------------------------------------------------------------ token usage
    def usage_summary(self) -> dict[str, Any]:
        """Totals by deployment and cost per invoice (estimates; calls without a verified price are counted, not costed)."""
        with self.repository.connection() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT deployment, COUNT(*) calls, SUM(COALESCE(input_tokens,0)) input_tokens, "
                "SUM(COALESCE(cached_input_tokens,0)) cached_input_tokens, SUM(COALESCE(output_tokens,0)) output_tokens, "
                "SUM(COALESCE(estimated_cost_usd,0)) estimated_cost_usd, "
                "SUM(CASE WHEN estimated_cost_usd IS NULL THEN 1 ELSE 0 END) unpriced_calls, "
                "AVG(latency_ms) avg_latency_ms FROM invoice_token_usage GROUP BY deployment").fetchall()]
            invoices = conn.execute("SELECT COUNT(DISTINCT invoice_id) c FROM invoice_token_usage").fetchone()["c"]
            predictions = conn.execute("SELECT COUNT(*) c FROM invoice_model_predictions").fetchone()["c"]
            with_llm = conn.execute("SELECT COUNT(DISTINCT prediction_id) c FROM invoice_token_usage").fetchone()["c"]
        total_cost = sum(r["estimated_cost_usd"] for r in rows)
        return {"kind": "estimated", "by_deployment": rows, "total_estimated_cost_usd": total_cost,
                "invoices_with_llm_usage": invoices,
                "cost_per_llm_invoice_usd": (total_cost / invoices) if invoices else None,
                "predictions": predictions, "predictions_without_any_llm_call": predictions - with_llm}
