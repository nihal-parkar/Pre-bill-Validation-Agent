"""Model registry: candidate -> evaluated -> owner-approved active, with rollback. Nothing here deploys anything.

Promotion only flips a status in the database after a signed-in human approves AND the evaluation on the test split
meets the safety criteria. Activating a registry entry never changes the live Foundry deployment or the rules engine;
that stays a separate, deliberate release step.
"""

from __future__ import annotations

import json
import os
from typing import Any
from uuid import uuid4

from app.services.repository import Repository

from .common import (LearningNotAllowedError, LearningNotFoundError, LearningStateError, LearningValidationError, clean_text,
                     is_agent_identity, now)
from .dataset import get_dataset
from .evaluation import compute_metrics, samples_from_rows
from .store import LearningStore

KINDS = ("rules", "llm_prompt", "fine_tuned")


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


class ModelRegistry:
    def __init__(self, repository: Repository, store: LearningStore | None = None):
        self.repository = repository
        self.store = store or LearningStore(repository)

    def register_candidate(self, *, name: str, kind: str, created_by: str, provider: str = "none", deployment: str | None = None,
                           prompt_version: str | None = None, rules_version: str | None = None,
                           training_dataset_id: str | None = None) -> dict[str, Any]:
        """Add a candidate. `name` must equal the model_name recorded on its predictions (so it can be evaluated)."""
        if kind not in KINDS:
            raise LearningValidationError(f"kind must be one of {', '.join(KINDS)}")
        if is_agent_identity(created_by):
            raise LearningNotAllowedError("A person registers candidates; an agent cannot.")
        model_id = str(uuid4())
        with self.repository.connection() as conn:
            conn.execute("INSERT INTO invoice_model_versions(model_version_id, name, kind, provider, deployment, prompt_version, "
                         "rules_version, training_dataset_id, status, created_by, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         (model_id, name, kind, provider, deployment, prompt_version, rules_version, training_dataset_id,
                          "candidate", created_by, now()))
            Repository._audit(conn, created_by, "model_candidate_registered", "model_version", model_id, {"name": name, "kind": kind})
        return self.get(model_id)

    def get(self, model_version_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            row = conn.execute("SELECT * FROM invoice_model_versions WHERE model_version_id=?", (model_version_id,)).fetchone()
        if row is None:
            raise LearningNotFoundError("Model version not found.")
        return dict(row)

    def list(self) -> list[dict[str, Any]]:
        with self.repository.connection() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM invoice_model_versions ORDER BY created_at DESC").fetchall()]

    def active(self) -> dict[str, Any] | None:
        with self.repository.connection() as conn:
            row = conn.execute("SELECT * FROM invoice_model_versions WHERE status='active'").fetchone()
        return dict(row) if row else None

    def evaluate(self, model_version_id: str, dataset_id: str, evaluated_by: str, split: str = "test") -> dict[str, Any]:
        """Score this model's recorded predictions against owner-verified truth for the dataset's invoices (local, no Azure)."""
        if split not in ("validation", "test"):
            raise LearningValidationError("Evaluate on the validation or test split.")
        model, dataset = self.get(model_version_id), get_dataset(self.repository, dataset_id)
        invoice_ids = set(dataset["manifest"]["split_invoice_ids"][split])
        rows = [r for r in self.store.verified_rows() if r["invoice_id"] in invoice_ids and r["model_name"] == model["name"]]
        if not rows:
            raise LearningStateError("No owner-verified predictions of this model exist for that split; nothing to evaluate.")
        metrics = compute_metrics(samples_from_rows(rows))
        with self.repository.connection() as conn:
            conn.execute("DELETE FROM invoice_evaluation_results WHERE model_version_id=? AND dataset_id=? AND split=?",
                         (model_version_id, dataset_id, split))  # re-running replaces the same measurement, nothing else
            conn.execute("INSERT INTO invoice_evaluation_results(evaluation_id, model_version_id, dataset_id, split, metrics_json, "
                         "sample_size, evaluated_by, evaluated_at) VALUES(?,?,?,?,?,?,?,?)",
                         (str(uuid4()), model_version_id, dataset_id, split, json.dumps(metrics), len(rows), evaluated_by, now()))
            Repository._audit(conn, evaluated_by, "model_evaluated", "model_version", model_version_id,
                              {"dataset_id": dataset_id, "split": split, "sample_size": len(rows)})
        return self.evaluation(model_version_id, dataset_id, split)

    def evaluation(self, model_version_id: str, dataset_id: str, split: str = "test") -> dict[str, Any] | None:
        with self.repository.connection() as conn:
            row = conn.execute("SELECT * FROM invoice_evaluation_results WHERE model_version_id=? AND dataset_id=? AND split=?",
                               (model_version_id, dataset_id, split)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["metrics"] = json.loads(out.pop("metrics_json"))
        return out

    def promote(self, model_version_id: str, *, approver: str, dataset_id: str, note: str | None = None) -> dict[str, Any]:
        """Make a candidate the active registry entry. Human approval + a passing test-split evaluation are both required."""
        if is_agent_identity(approver):
            raise LearningNotAllowedError("Only a signed-in human owner can promote a model.")
        model = self.get(model_version_id)
        if model["status"] != "candidate":
            raise LearningStateError(f"Only candidates can be promoted (this one is {model['status']}).")
        result = self.evaluation(model_version_id, dataset_id, "test")
        if result is None:
            raise LearningStateError("Evaluate the candidate on the test split before promotion.")
        minimum = int(_float_env("LEARNING_MIN_EVAL_SAMPLES", 20))
        if result["sample_size"] < minimum:
            raise LearningStateError(f"The evaluation has {result['sample_size']} samples; at least {minimum} are required.")
        far = result["metrics"]["false_acceptance_rate"]
        limit = _float_env("LEARNING_MAX_FALSE_ACCEPTANCE", 0.05)
        if far is None or far > limit:
            raise LearningStateError(f"False acceptance rate {far} exceeds the allowed {limit}; promotion refused.")
        current = self.active()
        if current:
            baseline = self.evaluation(current["model_version_id"], dataset_id, "test")
            if baseline and baseline["metrics"]["false_acceptance_rate"] is not None and far > baseline["metrics"]["false_acceptance_rate"]:
                raise LearningStateError("The candidate misses more real discrepancies than the active model; promotion refused.")
        with self.repository.connection() as conn:
            if current:
                conn.execute("UPDATE invoice_model_versions SET status='retired', decided_by=?, decided_at=? WHERE model_version_id=?",
                             (approver, now(), current["model_version_id"]))
            conn.execute("UPDATE invoice_model_versions SET status='active', replaced_model_version_id=?, decided_by=?, decided_at=?, "
                         "decision_note=? WHERE model_version_id=? AND status='candidate'",
                         (current["model_version_id"] if current else None, approver, now(), clean_text(note), model_version_id))
            Repository._audit(conn, approver, "model_promoted", "model_version", model_version_id,
                              {"replaced": current["model_version_id"] if current else None, "false_acceptance_rate": far})
        return self.get(model_version_id)

    def reject(self, model_version_id: str, *, approver: str, note: str | None = None) -> dict[str, Any]:
        if is_agent_identity(approver):
            raise LearningNotAllowedError("Only a signed-in human owner can reject a model.")
        if self.get(model_version_id)["status"] != "candidate":
            raise LearningStateError("Only candidates can be rejected.")
        with self.repository.connection() as conn:
            conn.execute("UPDATE invoice_model_versions SET status='rejected', decided_by=?, decided_at=?, decision_note=? "
                         "WHERE model_version_id=?", (approver, now(), clean_text(note), model_version_id))
            Repository._audit(conn, approver, "model_rejected", "model_version", model_version_id, {})
        return self.get(model_version_id)

    def rollback(self, *, approver: str, note: str | None = None) -> dict[str, Any]:
        """Re-activate the model the active one replaced. Returns the re-activated model."""
        if is_agent_identity(approver):
            raise LearningNotAllowedError("Only a signed-in human owner can roll back a model.")
        current = self.active()
        if current is None or not current["replaced_model_version_id"]:
            raise LearningStateError("There is no previous model to roll back to.")
        previous = self.get(current["replaced_model_version_id"])
        with self.repository.connection() as conn:
            conn.execute("UPDATE invoice_model_versions SET status='retired', decided_by=?, decided_at=?, decision_note=? "
                         "WHERE model_version_id=?", (approver, now(), clean_text(note) or "rolled back", current["model_version_id"]))
            conn.execute("UPDATE invoice_model_versions SET status='active', decided_by=?, decided_at=? WHERE model_version_id=?",
                         (approver, now(), previous["model_version_id"]))
            Repository._audit(conn, approver, "model_rolled_back", "model_version", current["model_version_id"],
                              {"restored": previous["model_version_id"]})
        return self.get(previous["model_version_id"])
