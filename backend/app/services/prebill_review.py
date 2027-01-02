"""Read models for the Pre-Bill screens: invoice list and the full review view."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any

import agents  # noqa: F401
from agents.prebill.context import add_related_invoices
from agents.prebill.rules_engine import evaluate

LABELS = {"passed": "PASS", "flagged": "FLAG", "held": "HOLD", "needs_review": "NEEDS_REVIEW"}
REVIEW_STATUSES = ("passed", "flagged", "held", "needs_review")


def label(status: str | None) -> str | None:
    return LABELS.get(status or "")


SORT_FIELDS = ("invoice_id", "amount", "invoice_date", "due_date", "customer_name", "severity", "status", "validated_at")
_SEVERITY_RANK = {None: -1, "none": 0, "low": 1, "medium": 2, "high": 3}


def _sort_key(field: str, item: dict[str, Any]) -> Any:
    """Sort value for one field. Amounts sort as numbers, severity by seriousness, text case-blind."""
    value = item.get(field)
    if field == "amount":
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return Decimal(0)
    if field == "severity":
        return _SEVERITY_RANK.get(value, -1)
    return str(value or "").lower()


def list_invoices(repo: Any, status: str | None = None, q: str | None = None,
                  limit: int = 100, offset: int = 0, *, severity: str | None = None,
                  customer_id: str | None = None, min_amount: Decimal | None = None,
                  max_amount: Decimal | None = None, sort_by: str = "invoice_id",
                  order: str = "asc") -> dict[str, Any]:
    """Invoices for the review screens: several filters can be combined, and sorting covers ALL
    matching invoices (not just the current page), so page 2 continues page 1 correctly."""
    if sort_by not in SORT_FIELDS:
        raise ValueError(f"sort_by must be one of {', '.join(SORT_FIELDS)}")
    if order not in ("asc", "desc"):
        raise ValueError("order must be 'asc' or 'desc'")
    sql = """SELECT i.invoice_id,i.invoice_number,i.customer_id,c.customer_name,i.po_number,
        i.stated_total,i.currency,i.invoice_date,i.due_date,
        COALESCE(r.status,'pending') AS status,r.prebill_json,r.updated_at
        FROM invoices i LEFT JOIN customers c ON c.customer_id=i.customer_id
        LEFT JOIN invoice_reviews r ON r.invoice_id=i.invoice_id ORDER BY i.invoice_id"""
    with repo.connection() as conn:
        rows = [dict(r) for r in conn.execute(sql)]
    needle = (q or "").strip().lower()
    items = []
    for row in rows:
        if status and row["status"] != status:
            continue
        if customer_id and row["customer_id"] != customer_id:
            continue
        if needle and needle not in " ".join(
            str(row[k]) for k in ("invoice_id", "invoice_number", "customer_name", "po_number")
        ).lower():
            continue
        amount = _sort_key("amount", {"amount": row["stated_total"]})
        if (min_amount is not None and amount < min_amount) or (max_amount is not None and amount > max_amount):
            continue
        result = json.loads(row["prebill_json"]) if row["prebill_json"] else {}
        if severity and (result.get("severity") or "none") != severity:
            continue
        items.append({
            "invoice_id": row["invoice_id"], "invoice_number": row["invoice_number"],
            "customer_id": row["customer_id"], "customer_name": row["customer_name"],
            "po_number": row["po_number"], "amount": row["stated_total"],
            "currency": row["currency"] or "INR", "status": row["status"],
            "decision": label(row["status"]), "severity": result.get("severity"),
            "validated_at": row["updated_at"] if result else None,
            "invoice_date": row["invoice_date"], "due_date": row["due_date"]})
    # Sort by the chosen field, then by invoice id so equal values keep a stable order.
    items.sort(key=lambda it: (_sort_key(sort_by, it), it["invoice_id"]), reverse=order == "desc")
    total = len(items)
    return {"items": items[offset:offset + limit], "count": total, "limit": limit, "offset": offset,
            "sort_by": sort_by, "order": order}


def status_counts(repo: Any) -> dict[str, int]:
    with repo.connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        rows = conn.execute(
            "SELECT status,COUNT(*) n FROM invoice_reviews GROUP BY status").fetchall()
    by = {r["status"]: r["n"] for r in rows}
    reviewed = sum(by.values())
    return {"total": total, "passed": by.get("passed", 0), "flagged": by.get("flagged", 0),
            "held": by.get("held", 0), "needs_review": by.get("needs_review", 0),
            "released": by.get("released", 0), "rejected": by.get("rejected", 0),
            "pending": max(total - reviewed, 0)}


def build_review(repo: Any, invoice_id: str) -> dict[str, Any] | None:
    record = repo.get_invoice(invoice_id)
    if record is None:
        return None
    with repo.connection() as conn:
        customer = conn.execute("SELECT * FROM customers WHERE customer_id=?",
                                (record["customer_id"],)).fetchone()
        approval = conn.execute(
            "SELECT * FROM approvals WHERE invoice_id=? ORDER BY created_at DESC LIMIT 1",
            (invoice_id,)).fetchone()
    status = repo.get_invoice_review_status(invoice_id) or "pending"
    latest = repo.get_latest_validation(invoice_id)
    stored = latest["result"] if latest else None

    # Deterministic working (line comparison, calculations) always comes from the rules engine.
    fresh = evaluate(add_related_invoices(repo, record))
    base = stored or {}
    variances = base.get("variances") or []
    for v in variances:
        v.setdefault("evidence", [])
    decision = label(status) if status in LABELS else (label(base.get("decision")) if base else None)
    shipment = record.get("shipment")
    acceptance = record.get("acceptance")
    return {
        "invoice": {k: v for k, v in record.items()
                    if k not in ("po", "shipment", "acceptance", "labels", "related_invoices")},
        "customer": dict(customer) if customer else None,
        "purchase_order": record.get("po"),
        "shipment": shipment,
        "acceptance": {"acceptance_id": record.get("acceptance_id"),
                       "signed": bool(acceptance and acceptance.get("signed")),
                       "received": bool(record.get("acceptance_received")),
                       "document_path": acceptance.get("document_path") if acceptance else None}
        if record.get("acceptance_id") else None,
        "status": status, "decision": decision,
        "severity": base.get("severity") if stored else None,
        "confidence": base.get("confidence") if stored else None,
        "engine": base.get("engine") if stored else None,
        "model_metadata": base.get("model_metadata") if stored else None,
        "validated_at": latest["created_at"] if latest else None,
        "line_comparison": fresh["line_comparison"] if stored else [],
        "variances": variances,
        "financials": fresh["financials"] if stored else None,
        "explanation": base.get("explanation") if stored else None,
        "recommended_correction": base.get("draft_fix") if stored else None,
        "evidence": base.get("evidence") or (fresh["evidence"] if stored else []),
        "approval": {"approved": True, "approval_id": approval["approval_id"],
                     "owner_email": approval["owner_email"], "created_at": approval["created_at"]}
        if approval else None,
        "release_allowed": status == "passed" and approval is None,
    }
