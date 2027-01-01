"""Continuous-learning routes (/api/v1/learning/...): owner-verified outcomes, history, datasets and the model registry.

Who may do what:
* READ     - predictions, verified cases, token usage, datasets, models, metrics.
* WRITE    - evaluate a model on a dataset (local calculation only).
* APPROVE  - everything that creates trusted labels or changes a model's status. It also requires a signed-in human
             owner: the admin API key and the agent key are refused, so an AI agent can never verify a label,
             build a dataset or promote a model.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.principal import Principal
from app.database.dialect import DatabaseOperationError
from app.services.learning.rule_suggestions import suggest_rule_improvements
from app.services.learning import (
    HistoricalCaseRetriever, LearningDuplicateError, LearningError, LearningNotAllowedError, LearningNotFoundError,
    LearningStateError, LearningStore, ModelRegistry, build_dataset, compute_metrics, list_datasets,
)
from app.services.learning.evaluation import samples_from_rows
from app.services.learning.finetune import fine_tuning_status
from app.services.repository import Repository

logger = logging.getLogger("billguard.learning.api")


class OutcomeBody(BaseModel):
    """The owner's verified answer about one prediction."""

    invoice_id: str = Field(min_length=1, max_length=64)
    prediction_id: str | None = Field(default=None, max_length=64, description="Leave empty for the latest prediction.")
    owner_decision: Literal["agrees", "disagrees"]
    final_outcome: Literal["valid", "discrepancy"]
    corrected_codes: list[str] = Field(default_factory=list, max_length=13)
    explanation: str | None = Field(default=None, max_length=500)
    owner_email: str | None = None


class DecisionBody(BaseModel):
    note: str | None = Field(default=None, max_length=500)
    owner_email: str | None = None


class CandidateBody(BaseModel):
    name: str = Field(min_length=1, max_length=200, description="Must equal the model_name recorded on its predictions.")
    kind: Literal["rules", "llm_prompt", "fine_tuned"]
    provider: str = Field(default="none", max_length=60)
    deployment: str | None = Field(default=None, max_length=120)
    prompt_version: str | None = Field(default=None, max_length=60)
    rules_version: str | None = Field(default=None, max_length=60)
    training_dataset_id: str | None = Field(default=None, max_length=64)
    owner_email: str | None = None


class DatasetBody(BaseModel):
    seed: int = Field(default=1337, ge=0, le=2**31 - 1)
    owner_email: str | None = None


class EvaluateBody(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=64)
    split: Literal["validation", "test"] = "test"


class PromoteBody(DecisionBody):
    dataset_id: str = Field(min_length=1, max_length=64)


def _http_error(error: Exception) -> HTTPException:
    if isinstance(error, LearningNotFoundError):
        return HTTPException(status_code=404, detail=str(error))
    if isinstance(error, (LearningDuplicateError, LearningStateError)):
        return HTTPException(status_code=409, detail=str(error))
    if isinstance(error, LearningNotAllowedError):
        return HTTPException(status_code=403, detail=str(error))
    if isinstance(error, LearningError):
        return HTTPException(status_code=422, detail=str(error))
    logger.error("Learning request failed: database error %s", type(error).__name__)  # type only: no connection details
    return HTTPException(status_code=503, detail="The database is temporarily unavailable. Please try again.")


def build_learning_router(*, read: Callable[..., Principal], write: Callable[..., Principal], approve: Callable[..., Principal],
                          repository: Repository, approval_owner: Callable[[Principal, str | None], str]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/learning")
    store = LearningStore(repository)
    registry = ModelRegistry(repository, store)
    retriever = HistoricalCaseRetriever(store)
    db_errors = (sqlite3.Error, DatabaseOperationError)

    def run(action: Callable[[], Any]) -> Any:
        try:
            return action()
        except (LearningError, *db_errors) as error:
            raise _http_error(error) from error

    @router.post("/invoice-feedback", status_code=201)
    def save_outcome(body: OutcomeBody, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)  # a human owner only; never an API key
        return run(lambda: store.record_owner_feedback(
            invoice_id=body.invoice_id, prediction_id=body.prediction_id, owner=owner, owner_decision=body.owner_decision,
            final_outcome=body.final_outcome, corrected_codes=body.corrected_codes, explanation=body.explanation))

    @router.post("/invoice-feedback/{feedback_id}/revoke")
    def revoke_outcome(feedback_id: str, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, None)
        return run(lambda: store.revoke_feedback(feedback_id, owner))

    @router.get("/predictions", dependencies=[Depends(read)])
    def predictions(invoice_id: str = Query(min_length=1, max_length=64), limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
        items = run(lambda: store.list_predictions(invoice_id, limit))
        return {"items": items, "count": len(items)}

    @router.get("/verified-cases", dependencies=[Depends(read)])
    def verified_cases(invoice_id: str = Query(min_length=1, max_length=64)) -> dict[str, Any]:
        """Similar owner-verified cases of the SAME customer as this invoice (small, supporting evidence only)."""
        def action() -> dict[str, Any]:
            from agents.prebill.context import add_related_invoices
            from agents.prebill.rules_engine import evaluate

            record = repository.get_invoice(invoice_id)
            if record is None:
                raise LearningNotFoundError("Invoice not found.")
            record = add_related_invoices(repository, record)
            cases = retriever.retrieve(record, evaluate(record))
            return {"items": cases, "count": len(cases), "scope": "same customer, owner_verified only"}
        return run(action)

    @router.get("/token-usage", dependencies=[Depends(read)])
    def token_usage() -> dict[str, Any]:
        return run(store.usage_summary)

    @router.get("/metrics", dependencies=[Depends(read)])
    def metrics() -> dict[str, Any]:
        """Accuracy, false acceptance and review rate of every recorded model against owner-verified outcomes."""
        def action() -> dict[str, Any]:
            by_model: dict[str, list[dict[str, Any]]] = {}
            for row in store.verified_rows():
                by_model.setdefault(row["model_name"], []).append(row)
            return {"label_source": "owner_verified", "models": {name: compute_metrics(samples_from_rows(rows)) for name, rows in by_model.items()}}
        return run(action)

    @router.get("/rule-suggestions", dependencies=[Depends(read)])
    def rule_suggestions() -> dict[str, Any]:
        """Suggest-only: recurring verified corrections per rule. Nothing is changed or activated."""
        return run(lambda: suggest_rule_improvements(store))

    @router.get("/fine-tuning-status", dependencies=[Depends(read)])
    def tuning_status(base_model: str = Query(min_length=1, max_length=80), region: str | None = None) -> dict[str, Any]:
        return fine_tuning_status(base_model, region)

    @router.post("/datasets", status_code=201)
    def create_dataset(body: DatasetBody, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)
        return run(lambda: build_dataset(repository, created_by=owner, seed=body.seed, store=store))

    @router.get("/datasets", dependencies=[Depends(read)])
    def datasets() -> dict[str, Any]:
        items = run(lambda: list_datasets(repository))
        return {"items": items, "count": len(items)}

    @router.post("/models", status_code=201)
    def register_model(body: CandidateBody, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)
        return run(lambda: registry.register_candidate(
            name=body.name, kind=body.kind, created_by=owner, provider=body.provider, deployment=body.deployment,
            prompt_version=body.prompt_version, rules_version=body.rules_version, training_dataset_id=body.training_dataset_id))

    @router.get("/models", dependencies=[Depends(read)])
    def models() -> dict[str, Any]:
        items = run(registry.list)
        return {"items": items, "count": len(items)}

    @router.post("/models/{model_version_id}/evaluate", dependencies=[Depends(write)])
    def evaluate_model(model_version_id: str, body: EvaluateBody) -> dict[str, Any]:
        return run(lambda: registry.evaluate(model_version_id, body.dataset_id, "system:evaluation", body.split))

    @router.post("/models/{model_version_id}/promote")
    def promote_model(model_version_id: str, body: PromoteBody, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)
        return run(lambda: registry.promote(model_version_id, approver=owner, dataset_id=body.dataset_id, note=body.note))

    @router.post("/models/{model_version_id}/reject")
    def reject_model(model_version_id: str, body: DecisionBody, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)
        return run(lambda: registry.reject(model_version_id, approver=owner, note=body.note))

    @router.post("/models/rollback")
    def rollback_model(body: DecisionBody, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)
        return run(lambda: registry.rollback(approver=owner, note=body.note))

    return router
