"""Added /api/v1 routes: login, dashboard, Pre-Bill review, collections, replies, drafts.

See docs/contracts/frontend_api.md. Safety rules enforced here:
* approve/reject/simulate-send require the APPROVE capability (human owner only;
  the agent API key does not have it);
* agents may create *pending* drafts and run sweeps, never approve or send them.
"""

from __future__ import annotations

import json
import secrets
from datetime import date
from decimal import Decimal
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

import agents  # noqa: F401
from agents.collections.draft_store import (
    DraftAuthorizationError,
    DraftNotFoundError,
    DraftStateError,
    DraftStoreError,
)
from app.auth import session
from app.auth.principal import Principal
from app.services import prebill_review
from app.services.collections_service import DuplicateDraftError, EmailDeliveryError
from app.services import email_provider
from app.services.repository import InvoiceStateConflictError


class LoginBody(BaseModel):
    email: str
    password: str


class RejectBody(BaseModel):
    note: str | None = None
    owner_email: str | None = None


class DecisionBody(BaseModel):
    note: str | None = None
    owner_email: str | None = None


class SweepBody(BaseModel):
    as_of_date: date | None = None
    customer_ids: list[str] | None = None


class DraftCreate(BaseModel):
    customer_id: str
    invoice_ids: list[str] = Field(min_length=1)
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=8000)
    action: str | None = None
    tone: str = "polite"
    review_reason: str = ""


def build_router(*, read, write, approve, repository, orchestrator, collections,
                 approval_owner: Callable[[Principal, str | None], str],
                 owner_email: str, owner_password: str | None, session_secret: str,
                 session_ttl_seconds: int, enable_login: bool) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def repo(request: Request):
        return request.app.state.repository

    def svc(request: Request):
        return request.app.state.collections

    def orch(request: Request):
        return request.app.state.orchestrator

    # ------------------------------------------------------------- login
    @router.post("/auth/login")
    def login(body: LoginBody):
        if not enable_login or not owner_password or not session_secret:
            raise HTTPException(
                status_code=503,
                detail="Owner login is not configured.",
            )
        email_ok = secrets.compare_digest(body.email.strip().casefold().encode(), owner_email.strip().casefold().encode())
        pass_ok = secrets.compare_digest(body.password.encode(), owner_password.encode())
        if not (email_ok and pass_ok):
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        token, expires = session.issue_token(owner_email, session_secret, session_ttl_seconds)
        repository.record_audit(owner_email, "owner_login", "session", owner_email, {})
        return {"token": token, "owner_email": owner_email, "expires_at": expires}

    # ------------------------------------------------------------- dashboard
    @router.get("/dashboard/summary", dependencies=[Depends(read)])
    def dashboard(request: Request):
        r, c = repo(request), svc(request)
        counts = prebill_review.status_counts(r)
        overview = c.overview()
        as_of = date.fromisoformat(overview["as_of_date"])
        perf = c.performance(as_of)
        high = [a for a in overview["accounts"] if a["risk_level"] == "high"]
        pending_invoices = counts["passed"] + counts["flagged"] + counts["held"] + counts["needs_review"]
        alerts: list[dict[str, Any]] = []
        if counts["held"]:
            alerts.append({"severity": "high", "title": f"{counts['held']} invoices on HOLD",
                           "detail": "Blocking exceptions (duplicate, missing acceptance, over-billing).",
                           "entity_type": "prebill", "entity_id": "held"})
        for a in high[:3]:
            alerts.append({"severity": "high", "title": f"High-risk account: {a['customer_name']}",
                           "detail": f"{a['overdue_amount']} overdue, oldest {a['oldest_days_overdue']} days. {a['next_action_reason']}",
                           "entity_type": "customer", "entity_id": a["customer_id"]})
        missed = [a for a in overview["accounts"] if "missed promise" in a["next_action_reason"]]
        for a in missed[:3]:
            alerts.append({"severity": "medium", "title": f"Missed promise: {a['customer_name']}",
                           "detail": a["next_action_reason"], "entity_type": "customer", "entity_id": a["customer_id"]})
        if perf["drafts_pending"]:
            alerts.append({"severity": "low", "title": f"{perf['drafts_pending']} message drafts awaiting approval",
                           "detail": "Nothing is sent until the owner approves.", "entity_type": "drafts", "entity_id": "pending"})
        activity = [{"timestamp": e["created_at"], "actor": e["actor"], "action": e["action"],
                     "entity_type": e["entity_type"], "entity_id": e["entity_id"]} for e in r.list_audit(limit=10)]
        return {
            "as_of_date": overview["as_of_date"], "data_source": "live",
            "invoices": {k: counts[k] for k in ("total", "passed", "flagged", "held", "needs_review", "pending", "released")},
            "pending_approvals": {"invoices": pending_invoices,
                                  "drafts": perf["drafts_pending"]},
            "receivables": overview["totals"], "ageing": overview["ageing"],
            "high_risk_customers": [{"customer_id": a["customer_id"], "customer_name": a["customer_name"],
                                     "risk_score": a["risk_score"], "total_outstanding": a["total_outstanding"]}
                                    for a in high],
            "collection_performance": perf, "recent_activity": activity, "alerts": alerts}

    # ------------------------------------------------------------- pre-bill
    @router.get("/prebill/invoices", dependencies=[Depends(read)])
    def prebill_list(request: Request, status: str | None = None, q: str | None = None,
                     limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                     severity: Literal["none", "low", "medium", "high"] | None = None,
                     customer_id: str | None = None, min_amount: Decimal | None = Query(None, ge=0),
                     max_amount: Decimal | None = Query(None, ge=0),
                     sort_by: Literal[prebill_review.SORT_FIELDS] = "invoice_id",  # type: ignore[valid-type]
                     order: Literal["asc", "desc"] = "asc"):
        """Filter (all optional, combinable) and sort the invoice list; defaults match the old behaviour."""
        if min_amount is not None and max_amount is not None and min_amount > max_amount:
            raise HTTPException(status_code=422, detail="min_amount cannot be greater than max_amount.")
        return prebill_review.list_invoices(
            repo(request), status, q, limit, offset, severity=severity, customer_id=customer_id,
            min_amount=min_amount, max_amount=max_amount, sort_by=sort_by, order=order)

    @router.get("/prebill/invoices/{invoice_id}/review", dependencies=[Depends(read)])
    def prebill_review_view(invoice_id: str, request: Request):
        review = prebill_review.build_review(repo(request), invoice_id)
        if review is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        return review

    @router.post("/invoices/{invoice_id}/reject")
    def reject_invoice(invoice_id: str, body: RejectBody, request: Request,
                       principal: Principal = Depends(approve)):
        owner = approval_owner(principal, body.owner_email)
        try:
            return repo(request).reject_invoice(
                invoice_id, owner, body.note,
                actor=None if principal.kind == "api_key" else principal.audit_actor)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Invoice not found.") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    # ------------------------------------------------------------- collections
    @router.get("/collections/overview", dependencies=[Depends(read)])
    def coll_overview(request: Request, as_of: date | None = None):
        return svc(request).overview(as_of)

    @router.get("/collections/overdue-invoices", dependencies=[Depends(read)])
    def coll_overdue(request: Request, as_of: date | None = None, customer_id: str | None = None,
                     bucket: str | None = None):
        return svc(request).overdue_invoices(as_of, customer_id, bucket)

    @router.get("/collections/customers/{customer_id}", dependencies=[Depends(read)])
    def coll_customer(customer_id: str, request: Request, as_of: date | None = None):
        detail = svc(request).customer_detail(customer_id, as_of)
        if detail is None:
            raise HTTPException(status_code=404, detail="Customer not found.")
        return detail

    @router.get("/collections/status/{invoice_id}", dependencies=[Depends(read)])
    def coll_status(invoice_id: str, request: Request, as_of: date | None = None):
        status = svc(request).invoice_status(invoice_id, as_of)
        if status is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        return status

    @router.post("/collections/sweep")
    def coll_sweep(body: SweepBody, request: Request, principal: Principal = Depends(write)):
        return svc(request).sweep(body.as_of_date, body.customer_ids, actor=principal.audit_actor)

    # ------------------------------------------------------------- replies
    @router.get("/replies", dependencies=[Depends(read)])
    def replies(request: Request, customer_id: str | None = None, category: str | None = None):
        return svc(request).list_replies(customer_id, category)

    @router.post("/replies/{reply_id}/process")
    def process_reply(reply_id: str, request: Request, principal: Principal = Depends(write)):
        o = orch(request)

        def recheck(invoice_id: str) -> dict[str, Any]:
            try:
                return o.check_invoice(invoice_id)
            except (KeyError, InvoiceStateConflictError, ValueError, RuntimeError) as error:
                return {"decision": f"recheck_failed:{type(error).__name__}"}

        result = svc(request).process_reply(reply_id, recheck, actor=principal.audit_actor)
        if result is None:
            raise HTTPException(status_code=404, detail="Reply not found.")
        return result

    # ------------------------------------------------------------- drafts
    @router.get("/drafts", dependencies=[Depends(read)])
    def drafts(request: Request, status: str | None = None, customer_id: str | None = None):
        c = svc(request)
        items = [c.draft_view(d) for d in c.list_drafts(status)]
        if customer_id:
            items = [i for i in items if i["customer_id"] == customer_id]
        return {"items": items, "count": len(items)}

    @router.get("/drafts/{draft_id}", dependencies=[Depends(read)])
    def draft(draft_id: str, request: Request):
        c = svc(request)
        try:
            return c.draft_view(c.drafts.get_draft(draft_id))
        except DraftNotFoundError as error:
            raise HTTPException(status_code=404, detail="Draft not found.") from error
        except DraftStoreError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.post("/drafts", status_code=201)
    def create_draft(body: DraftCreate, request: Request, principal: Principal = Depends(write)):
        c = svc(request)
        try:
            stored = c.create_draft(body.customer_id, body.invoice_ids, body.subject, body.body,
                                    body.action, body.tone, body.review_reason, source_id=principal.audit_actor)
        except DuplicateDraftError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (ValueError, DraftStoreError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        c.repo.record_audit(principal.audit_actor, "draft_created", "draft", stored.draft_id,
                            {"customer_id": body.customer_id, "previous_status": "none", "new_status": "pending"})
        return c.draft_view(stored)

    def _decide(draft_id: str, body: DecisionBody, request: Request, principal: Principal, ok: bool):
        owner = approval_owner(principal, body.owner_email)
        try:
            return svc(request).decide_draft(draft_id, owner, ok, body.note, principal.audit_actor)
        except DraftNotFoundError as error:
            raise HTTPException(status_code=404, detail="Draft not found.") from error
        except DraftAuthorizationError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        except DraftStateError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except DraftStoreError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.post("/drafts/{draft_id}/approve")
    def approve_draft(draft_id: str, body: DecisionBody, request: Request, principal: Principal = Depends(approve)):
        return _decide(draft_id, body, request, principal, True)

    @router.post("/drafts/{draft_id}/reject")
    def reject_draft(draft_id: str, body: DecisionBody, request: Request, principal: Principal = Depends(approve)):
        return _decide(draft_id, body, request, principal, False)

    @router.post("/drafts/{draft_id}/simulate-send")
    def simulate_send(draft_id: str, request: Request, principal: Principal = Depends(approve)):
        approval_owner(principal, None)
        try:
            return svc(request).simulate_send(draft_id, principal.audit_actor)
        except DraftNotFoundError as error:
            raise HTTPException(status_code=404, detail="Draft not found.") from error
        except DraftStateError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except DraftStoreError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.post("/drafts/{draft_id}/send")
    def send_draft(draft_id: str, request: Request, principal: Principal = Depends(approve)):
        """Send an owner-approved draft through the configured provider (EMAIL_PROVIDER; default simulated)."""
        approval_owner(principal, None)
        try:
            provider = email_provider.get_email_provider()
            return svc(request).send_approved(draft_id, principal.audit_actor, provider)
        except email_provider.EmailConfigurationError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except DraftNotFoundError as error:
            raise HTTPException(status_code=404, detail="Draft not found.") from error
        except DraftStateError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except EmailDeliveryError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        except DraftStoreError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.get("/email/status", dependencies=[Depends(read)])
    def email_status():
        """Which email provider is selected and whether it is configured (never claims live verification)."""
        return email_provider.provider_status()

    # ------------------------------------------------------------- approvals
    @router.get("/approvals/pending", dependencies=[Depends(read)])
    def approvals_pending(request: Request):
        r, c = repo(request), svc(request)
        invoices = [i for i in prebill_review.list_invoices(r, limit=500)["items"]
                    if i["status"] in prebill_review.REVIEW_STATUSES]
        return {"invoices": invoices, "drafts": [c.draft_view(d) for d in c.list_drafts("pending")]}

    @router.get("/approvals/history", dependencies=[Depends(read)])
    def approvals_history(request: Request):
        r, c = repo(request), svc(request)
        items: list[dict[str, Any]] = []
        with r.connection() as conn:
            for a in conn.execute("SELECT * FROM approvals"):
                cust = conn.execute("SELECT customer_id FROM invoices WHERE invoice_id=?", (a["invoice_id"],)).fetchone()
                items.append({"type": "invoice_release", "reference": a["approval_id"], "entity_id": a["invoice_id"],
                              "customer_id": cust["customer_id"] if cust else None, "decided_by": a["owner_email"],
                              "note": a["note"], "timestamp": a["created_at"], "reason": "Owner approved release"})
            for e in conn.execute("SELECT * FROM audit_events WHERE action='invoice_release_rejected'"):
                detail = json.loads(e["detail_json"])
                items.append({"type": "invoice_rejected", "reference": detail.get("approval_reference", e["event_id"]),
                              "entity_id": e["entity_id"], "customer_id": None,
                              "decided_by": detail.get("owner_email", e["actor"]), "note": detail.get("note"),
                              "timestamp": e["created_at"], "reason": "Owner rejected release"})
        by_id = {d.draft_id: d for d in c.drafts.list_all()}
        mapping = {"approved": "draft_approved", "rejected": "draft_rejected", "sent": "draft_sent"}
        for ev in c.drafts.list_all_events():
            if ev["action"] in mapping and ev["draft_id"] in by_id:
                d = by_id[ev["draft_id"]].draft
                items.append({"type": mapping[ev["action"]], "reference": ev["draft_id"], "entity_id": ev["draft_id"],
                              "customer_id": d.customer_id, "decided_by": ev["actor"], "note": None,
                              "timestamp": ev["created_at"], "reason": d.review_reason})
        items.sort(key=lambda i: i["timestamp"], reverse=True)
        return {"items": items}

    return router
