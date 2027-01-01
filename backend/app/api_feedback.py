"""Owner feedback and learning-proposal routes (/api/v1/feedback, /api/v1/learning).

Who may do what (the same rules as the rest of the API):
* READ     - list feedback, proposals and approved examples.
* WRITE    - generate and evaluate proposals (the agent key may do this; proposals only
             ever start as ``pending``).
* APPROVE  - record feedback and approve/reject proposals. This also requires a signed-in
             *human* owner: the admin API key and the agent key are refused.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.principal import Principal
from app.database.dialect import DatabaseOperationError
from app.services.feedback_learning import (
    ApprovalNotAllowedError,
    DuplicateFeedbackError,
    FeedbackError,
    FeedbackLearningService,
    FeedbackNotFoundError,
    FeedbackValidationError,
    ProposalStateError,
)
from app.services.repository import Repository

logger = logging.getLogger("billguard.feedback.api")


class FeedbackBody(BaseModel):
    """What an owner sends when reviewing a validation result."""

    invoice_id: str = Field(min_length=1, max_length=64, description="Invoice that was validated.")
    validation_id: str | None = Field(
        default=None, max_length=64,
        description="Optional. Leave empty to use the invoice's latest validation.",
    )
    feedback_type: Literal["confirmed_discrepancy", "false_positive", "missed_issue"]
    rule_code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,59}$", description="For example price_mismatch.")
    note: str | None = Field(default=None, max_length=500, description="Optional short reason; no customer data.")
    owner_email: str | None = None


class DecisionBody(BaseModel):
    note: str | None = Field(default=None, max_length=500)
    owner_email: str | None = None
    acknowledge_weakening: bool = Field(
        default=False,
        description="Required to approve a proposal that could make validation more lenient.",
    )


def _http_error(error: Exception) -> HTTPException:
    """Turn a service error into a clear HTTP status. Database trouble becomes 503."""
    if isinstance(error, FeedbackNotFoundError):
        return HTTPException(status_code=404, detail=str(error))
    if isinstance(error, (DuplicateFeedbackError, ProposalStateError)):
        return HTTPException(status_code=409, detail=str(error))
    if isinstance(error, ApprovalNotAllowedError):
        return HTTPException(status_code=403, detail=str(error))
    if isinstance(error, FeedbackError):  # includes FeedbackValidationError
        return HTTPException(status_code=422, detail=str(error))
    # A database problem: log only the error type (never connection details).
    logger.error("Feedback request failed: database error %s", type(error).__name__)
    return HTTPException(
        status_code=503, detail="The database is temporarily unavailable. Please try again."
    )


def build_feedback_router(
    *,
    read: Callable[..., Principal],
    write: Callable[..., Principal],
    approve: Callable[..., Principal],
    repository: Repository,
    approval_owner: Callable[[Principal, str | None], str],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    service = FeedbackLearningService(repository)
    db_errors = (sqlite3.Error, DatabaseOperationError)

    def run(action: Callable[[], Any]) -> Any:
        try:
            return action()
        except (FeedbackError, *db_errors) as error:
            raise _http_error(error) from error

    @router.post("/feedback", status_code=201)
    def create_feedback(body: FeedbackBody, principal: Principal = Depends(approve)) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)  # human owner only
        return run(lambda: service.record_feedback(
            invoice_id=body.invoice_id, validation_id=body.validation_id,
            feedback_type=body.feedback_type, rule_code=body.rule_code,
            note=body.note, owner=owner,
        ))

    @router.get("/feedback", dependencies=[Depends(read)])
    def list_feedback(
        invoice_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        items = run(lambda: service.list_feedback(invoice_id=invoice_id, limit=limit, offset=offset))
        return {"items": items, "limit": limit, "offset": offset, "count": len(items)}

    @router.get("/learning/proposals", dependencies=[Depends(read)])
    def list_proposals(
        status: Literal["pending", "approved", "rejected"] | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        items = run(lambda: service.list_proposals(status=status, limit=limit, offset=offset))
        return {"items": items, "limit": limit, "offset": offset, "count": len(items)}

    @router.post("/learning/proposals/generate", dependencies=[Depends(write)])
    def generate_proposals() -> dict[str, Any]:
        created = run(service.generate_proposals)
        return {"created": created, "count": len(created)}

    @router.post("/learning/proposals/{proposal_id}/evaluate", dependencies=[Depends(write)])
    def evaluate_proposal(proposal_id: str) -> dict[str, Any]:
        return run(lambda: service.evaluate_proposal(proposal_id))

    @router.post("/learning/proposals/{proposal_id}/approve")
    def approve_proposal(
        proposal_id: str, body: DecisionBody, principal: Principal = Depends(approve)
    ) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)
        return run(lambda: service.approve_proposal(
            proposal_id, owner=owner, note=body.note,
            acknowledge_weakening=body.acknowledge_weakening,
        ))

    @router.post("/learning/proposals/{proposal_id}/reject")
    def reject_proposal(
        proposal_id: str, body: DecisionBody, principal: Principal = Depends(approve)
    ) -> dict[str, Any]:
        owner = approval_owner(principal, body.owner_email)
        return run(lambda: service.reject_proposal(proposal_id, owner=owner, note=body.note))

    @router.get("/learning/approved-examples", dependencies=[Depends(read)])
    def approved_examples() -> dict[str, Any]:
        items = run(service.approved_examples)
        return {"items": items, "count": len(items)}

    return router
