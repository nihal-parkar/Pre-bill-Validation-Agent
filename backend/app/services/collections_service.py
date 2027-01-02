"""Collections business service on top of the backend database.

It reuses the existing Collections building blocks (``PaymentTracker`` for customer
state, ``DraftStore`` for owner-approval drafts, ``CustomerReplyHandler`` rules) and the
deterministic analytics in ``agents.collections.analytics``. It never sends anything:
drafts stay ``pending`` until the owner approves, and even then "send" is simulated.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import agents  # noqa: F401  (adds backend/ to sys.path)
from agents.collections import analytics
from agents.guardrails import scan_record
from agents.collections.draft_store import DraftStore, StoredDraft
from agents.collections.payment_tracker import ActivePromiseConflictError, PaymentTracker
from agents.collections.rules_classifier import classify
from agents.collections.schemas import ActionType, DraftMessage
from app.config import APPROVAL_OWNER_EMAIL, AS_OF_DATE

D = Decimal
HISTORY_ACTIONS = {"reminder", "firm_reminder", "escalation"}
TONES = {"reminder": "polite", "firm_reminder": "firm", "escalation": "formal"}


class EmailDeliveryError(RuntimeError):
    """The email provider could not deliver an approved draft."""


class DuplicateDraftError(ValueError):
    """A pending or approved (not yet sent) draft already covers this customer/action/invoices."""


def api_status(status: str) -> str:
    """The draft store calls it 'pending_approval'; the API contract says 'pending'."""
    return "pending" if status == "pending_approval" else status


def db_status(status: str | None) -> str | None:
    return "pending_approval" if status == "pending" else status


def _s(value: Decimal) -> str:
    return f"{analytics.money(value):.2f}"


class CollectionsService:
    def __init__(self, repository: Any, owner_email: str | None = None) -> None:
        self.repo = repository
        self.tracker = PaymentTracker(repository.path)
        self.drafts = DraftStore(repository.path, owner_email or APPROVAL_OWNER_EMAIL)
        self.default_as_of = date.fromisoformat(AS_OF_DATE)

    # ------------------------------------------------------------------ seeding
    def seed(self, data_dir: Path) -> None:
        """Load collections source data into the backend database once (idempotent)."""
        data_dir = Path(data_dir)

        def rows(name: str) -> list[dict[str, str]]:
            path = data_dir / name
            if not path.is_file():
                return []
            with path.open(newline="", encoding="utf-8") as handle:
                return list(csv.DictReader(handle))

        with self.repo.connection() as conn:
            invoices = {r["invoice_id"]: r for r in conn.execute(
                "SELECT invoice_id,currency FROM invoices").fetchall()}
            if not invoices:
                return
            if not conn.execute("SELECT 1 FROM payments LIMIT 1").fetchone():
                for r in rows("payments.csv"):
                    if r["invoice_id"] not in invoices:
                        continue
                    conn.execute(
                        """INSERT OR IGNORE INTO payments(payment_id,invoice_id,amount,currency,
                        paid_at,method,reference,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (r["payment_id"], r["invoice_id"], r["amount_paid"],
                         invoices[r["invoice_id"]]["currency"] or "INR", r["payment_date"],
                         "bank_transfer", r["payment_id"], "completed", r["payment_date"]),
                    )
            if not conn.execute("SELECT 1 FROM collection_activities LIMIT 1").fetchone():
                for r in rows("collection_history.csv"):
                    if r["invoice_id"] not in invoices:
                        continue
                    conn.execute(
                        """INSERT OR IGNORE INTO collection_activities(activity_id,invoice_id,
                        activity_type,status,scheduled_at,outcome,notes,created_by,created_at)
                        VALUES(?,?,?,?,?,?,?,?,?)""",
                        (r["history_id"], r["invoice_id"], r["action_type"], "completed",
                         r["action_date"], None, r["note"], "historical-seed", r["action_date"]),
                    )
            if not conn.execute("SELECT 1 FROM customer_replies LIMIT 1").fetchone():
                for r in rows("customer_replies.csv"):  # true_category labels are NOT loaded
                    conn.execute(
                        "INSERT OR IGNORE INTO customer_replies VALUES(?,?,?,?,?,?)",
                        (r["reply_id"], r["customer_id"], r["invoice_id"], r["received_date"],
                         r["subject"], r["body"]),
                    )
            for r in rows("customer_contacts.csv"):
                conn.execute("INSERT OR IGNORE INTO customer_contacts VALUES(?,?,?)",
                             (r["customer_id"], r["contact_name"], r["email"]))
            for r in rows("released_invoices.csv"):
                conn.execute("INSERT OR IGNORE INTO released_invoices VALUES(?)", (r["invoice_id"],))
            history = conn.execute(
                """SELECT a.activity_type,a.scheduled_at,a.invoice_id,i.customer_id
                FROM collection_activities a JOIN invoices i ON i.invoice_id=a.invoice_id
                WHERE a.created_by='historical-seed' ORDER BY a.scheduled_at,a.activity_id"""
            ).fetchall()
        for h in history:  # give the tracker its memory so completed steps are never repeated
            if h["activity_type"] in HISTORY_ACTIONS:
                self.tracker.record_completed_action(
                    h["customer_id"], h["invoice_id"], ActionType(h["activity_type"]),
                    date.fromisoformat(h["scheduled_at"]))

    # --------------------------------------------------------------- data access
    def _as_of(self, as_of: date | str | None) -> date:
        if as_of is None:
            return self.default_as_of
        return as_of if isinstance(as_of, date) else date.fromisoformat(as_of)

    def _load(
        self, as_of: date, customer_ids: list[str] | None = None
    ) -> dict[str, Any]:
        scope = tuple(dict.fromkeys(customer_ids or ()))
        customer_filter = (
            f" WHERE customer_id IN ({','.join('?' for _ in scope)})"
            if scope
            else ""
        )
        with self.repo.connection() as conn:
            customers = {
                r["customer_id"]: dict(r)
                for r in conn.execute(
                    "SELECT * FROM customers" + customer_filter, scope
                )
            }
            if scope:
                released_rows = conn.execute(
                    """SELECT r.invoice_id FROM released_invoices r
                    JOIN invoices i ON i.invoice_id=r.invoice_id
                    WHERE i.customer_id IN ("""
                    + ",".join("?" for _ in scope)
                    + ")",
                    scope,
                )
            else:
                released_rows = conn.execute(
                    "SELECT invoice_id FROM released_invoices"
                )
            released = {r["invoice_id"] for r in released_rows}
            invoice_filter = (
                f" WHERE customer_id IN ({','.join('?' for _ in scope)})"
                if scope
                else ""
            )
            invoices = [dict(r) for r in conn.execute(
                """SELECT invoice_id,invoice_number,customer_id,invoice_date,due_date,
                stated_total,currency FROM invoices""" + invoice_filter,
                scope,
            )]
            payment_filter = (
                " AND i.customer_id IN ("
                + ",".join("?" for _ in scope)
                + ")"
                if scope
                else ""
            )
            payments = [dict(r) for r in conn.execute(
                """SELECT p.payment_id,p.invoice_id,p.amount,p.paid_at FROM payments p
                JOIN invoices i ON i.invoice_id=p.invoice_id
                WHERE p.status='completed'""" + payment_filter,
                scope,
            )]
            activity_filter = (
                " WHERE i.customer_id IN ("
                + ",".join("?" for _ in scope)
                + ")"
                if scope
                else ""
            )
            activities = [dict(r) for r in conn.execute(
                """SELECT a.activity_id,a.invoice_id,a.activity_type,a.scheduled_at,a.notes,
                i.customer_id FROM collection_activities a JOIN invoices i ON i.invoice_id=a.invoice_id
                """ + activity_filter + " ORDER BY a.scheduled_at DESC",
                scope,
            )]
        if released:
            invoices = [i for i in invoices if i["invoice_id"] in released]
        paid: dict[str, Decimal] = defaultdict(D)
        for p in payments:
            if date.fromisoformat(p["paid_at"][:10]) <= as_of:
                paid[p["invoice_id"]] += D(p["amount"])
        return {"customers": customers, "invoices": invoices, "paid": paid,
                "payments": payments, "activities": activities}

    def _build(
        self, as_of: date, customer_ids: list[str] | None = None
    ) -> dict[str, Any]:
        data = self._load(as_of, customer_ids)
        pending = self.drafts.list_pending()
        pending_by_customer: dict[str, list[str]] = defaultdict(list)
        for stored in pending:
            pending_by_customer[stored.draft.customer_id].extend(stored.draft.invoice_ids)

        window_start = as_of - timedelta(days=365)
        sales: dict[str, Decimal] = defaultdict(D)
        open_by_customer: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for inv in data["invoices"]:
            invoice_date = date.fromisoformat(inv["invoice_date"])
            total = analytics.money(D(inv["stated_total"]))
            if window_start < invoice_date <= as_of:
                sales[inv["customer_id"]] += total
            if invoice_date > as_of:
                continue
            outstanding = total - data["paid"].get(inv["invoice_id"], D(0))
            if outstanding > 0:
                due = date.fromisoformat(inv["due_date"])
                days = analytics.days_overdue(due, as_of)
                open_by_customer[inv["customer_id"]].append({
                    "invoice_id": inv["invoice_id"], "invoice_number": inv["invoice_number"],
                    "customer_id": inv["customer_id"], "due_date": inv["due_date"],
                    "days_overdue": days, "ageing_bucket": analytics.ageing_bucket(days),
                    "amount_outstanding": outstanding, "currency": inv["currency"] or "INR"})

        accounts = []
        for cid, customer in data["customers"].items():
            open_inv = open_by_customer.get(cid, [])
            if not open_inv:
                continue
            state = self.tracker.get_state(cid)
            total = sum((i["amount_outstanding"] for i in open_inv), D(0))
            overdue_items = [i for i in open_inv if i["days_overdue"] > 0]
            overdue = sum((i["amount_outstanding"] for i in overdue_items), D(0))
            oldest = max((i["days_overdue"] for i in overdue_items), default=0)
            missed = bool(state.promise_date and state.promise_date < as_of)
            score = analytics.risk_score(oldest, overdue, total,
                                         int(customer["historical_avg_days_to_pay"]),
                                         state.dispute_open, missed)
            action, reason = analytics.next_action(
                oldest, state.steps_taken, [i["invoice_id"] for i in overdue_items],
                state.dispute_open, state.promise_date, as_of,
                pending_draft=bool(pending_by_customer.get(cid)))
            last_activity = next((a for a in data["activities"] if a["customer_id"] == cid), None)
            accounts.append({
                "customer_id": cid, "customer_name": customer["customer_name"],
                "region": customer["region"], "risk_score": score,
                "risk_level": analytics.risk_level(score),
                "total_outstanding": _s(total), "overdue_amount": _s(overdue),
                "oldest_days_overdue": oldest, "open_invoices": len(open_inv),
                "overdue_invoices": len(overdue_items),
                "dso_days": _s(analytics.dso_days(total, sales.get(cid, D(0)))),
                "next_action": action, "next_action_reason": reason,
                "dispute_open": state.dispute_open,
                "promise_date": state.promise_date.isoformat() if state.promise_date else None,
                "last_action": last_activity["activity_type"] if last_activity else None,
                "last_action_date": last_activity["scheduled_at"][:10] if last_activity else None,
                "_open": open_inv, "_total": total, "_overdue": overdue, "_sales": sales.get(cid, D(0)),
            })
        accounts.sort(key=lambda a: (-a["risk_score"], -a["_overdue"], a["customer_id"]))
        for rank, account in enumerate(accounts, 1):
            account["priority_rank"] = rank
        return {"as_of": as_of, "accounts": accounts, "data": data, "sales": sales}

    @staticmethod
    def _public(account: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in account.items() if not k.startswith("_")}

    # --------------------------------------------------------------- queries
    def overview(self, as_of: date | str | None = None) -> dict[str, Any]:
        built = self._build(self._as_of(as_of))
        accounts = built["accounts"]
        total = sum((a["_total"] for a in accounts), D(0))
        overdue = sum((a["_overdue"] for a in accounts), D(0))
        sales = sum(built["sales"].values(), D(0))
        return {
            "as_of_date": built["as_of"].isoformat(),
            "totals": {
                "total_outstanding": _s(total), "overdue_amount": _s(overdue),
                "dso_days": _s(analytics.dso_days(total, sales)),
                "open_invoices": sum(a["open_invoices"] for a in accounts),
                "overdue_invoices": sum(a["overdue_invoices"] for a in accounts),
                "customers_with_balance": len(accounts)},
            "ageing": self._ageing(accounts),
            "accounts": [self._public(a) for a in accounts],
        }

    @staticmethod
    def _ageing(accounts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        buckets = {b: {"bucket": b, "amount": D(0), "invoices": 0}
                   for b in ("current", "1-30", "31-60", "61-90", "90+")}
        for account in accounts:
            for inv in account["_open"]:
                row = buckets[inv["ageing_bucket"]]
                row["amount"] += inv["amount_outstanding"]
                row["invoices"] += 1
        return [{**b, "amount": _s(b["amount"])} for b in buckets.values()]

    def overdue_invoices(self, as_of=None, customer_id: str | None = None,
                         bucket: str | None = None) -> dict[str, Any]:
        built = self._build(self._as_of(as_of))
        items = []
        for account in built["accounts"]:
            if customer_id and account["customer_id"] != customer_id:
                continue
            for inv in account["_open"]:
                if inv["days_overdue"] <= 0 or (bucket and inv["ageing_bucket"] != bucket):
                    continue
                items.append({**inv, "customer_name": account["customer_name"],
                              "amount_outstanding": _s(inv["amount_outstanding"]),
                              "next_action": account["next_action"]})
        items.sort(key=lambda i: -i["days_overdue"])
        return {"as_of_date": built["as_of"].isoformat(), "items": items, "count": len(items)}

    def customer_detail(self, customer_id: str, as_of=None) -> dict[str, Any] | None:
        built = self._build(self._as_of(as_of))
        account = next((a for a in built["accounts"] if a["customer_id"] == customer_id), None)
        customer = built["data"]["customers"].get(customer_id)
        if customer is None:
            return None
        if account is None:  # customer without an open balance
            account = {"customer_id": customer_id, "customer_name": customer["customer_name"],
                       "region": customer["region"], "risk_score": 0, "risk_level": "low",
                       "priority_rank": None, "total_outstanding": "0.00", "overdue_amount": "0.00",
                       "oldest_days_overdue": 0, "open_invoices": 0, "overdue_invoices": 0,
                       "dso_days": "0.00", "next_action": "none",
                       "next_action_reason": "No open balance.", "dispute_open": False,
                       "promise_date": None, "last_action": None, "last_action_date": None, "_open": []}
        state = self.tracker.get_state(customer_id)
        invoice_ids = {i["invoice_id"] for i in built["data"]["invoices"] if i["customer_id"] == customer_id}
        return {
            "account": self._public(account),
            "invoices": [{**i, "amount_outstanding": _s(i["amount_outstanding"]),
                          "customer_name": customer["customer_name"], "next_action": account["next_action"]}
                         for i in account["_open"]],
            "payments": [{"payment_id": p["payment_id"], "invoice_id": p["invoice_id"],
                          "payment_date": p["paid_at"][:10], "amount_paid": _s(D(p["amount"]))}
                         for p in built["data"]["payments"] if p["invoice_id"] in invoice_ids],
            "history": [{"history_id": a["activity_id"], "invoice_id": a["invoice_id"],
                         "action_type": a["activity_type"], "action_date": a["scheduled_at"][:10],
                         "note": a["notes"]}
                        for a in built["data"]["activities"] if a["customer_id"] == customer_id],
            "replies": self.list_replies(customer_id=customer_id, as_of=as_of)["items"],
            "drafts": [self.draft_view(d) for d in self.drafts.list_all()
                       if d.draft.customer_id == customer_id],
            "state": state.model_dump(mode="json"),
        }

    def invoice_status(self, invoice_id: str, as_of=None) -> dict[str, Any] | None:
        inv = self.repo.get_invoice(invoice_id)
        if inv is None:
            return None
        as_of_date = self._as_of(as_of)
        data = self._load(as_of_date)
        total = analytics.money(D(inv["stated_total"]))
        balance = total - data["paid"].get(invoice_id, D(0))
        days = analytics.days_overdue(date.fromisoformat(inv["due_date"]), as_of_date)
        state = self.tracker.get_state(inv["customer_id"])
        pending = [s.draft_id for s in self.drafts.list_pending() if invoice_id in s.draft.invoice_ids]
        return {"invoice_id": invoice_id, "customer_id": inv["customer_id"], "balance": _s(max(balance, D(0))),
                "days_overdue": days, "ageing_bucket": analytics.ageing_bucket(days), "paid": balance <= 0,
                "dispute_open": invoice_id in state.disputed_invoice_ids,
                "promise_date": state.promise_date.isoformat()
                if state.promise_invoice_id == invoice_id and state.promise_date else None,
                "steps_taken": [s for s in state.steps_taken if s.startswith(f"{invoice_id}:")],
                "pending_draft_ids": pending}

    # --------------------------------------------------------------- drafts
    def draft_view(self, stored: StoredDraft) -> dict[str, Any]:
        d = stored.draft
        with self.repo.connection() as conn:
            row = conn.execute("SELECT customer_name FROM customers WHERE customer_id=?",
                               (d.customer_id,)).fetchone()
        events = [e for e in self.drafts.list_all_events() if e["draft_id"] == stored.draft_id]
        decided = next((e for e in events if e["action"] in ("approved", "rejected")), None)
        return {"draft_id": stored.draft_id, "customer_id": d.customer_id,
                "customer_name": row["customer_name"] if row else d.customer_id,
                "invoice_ids": list(d.invoice_ids), "action": d.action.value if d.action else None,
                "tone": d.tone, "subject": d.subject, "body": d.body, "to_email": d.to_email,
                "status": api_status(d.status.value), "review_reason": d.review_reason,
                "created_at": stored.created_at, "decided_by": d.decided_by,
                "decided_at": decided["created_at"] if decided else None}

    def list_drafts(self, status: str | None = None) -> list[StoredDraft]:
        return self.drafts.list_all(db_status(status))

    def contact_email(self, customer_id: str) -> str | None:
        with self.repo.connection() as conn:
            row = conn.execute("SELECT email FROM customer_contacts WHERE customer_id=?",
                               (customer_id,)).fetchone()
        return row["email"] if row else None

    def create_draft(self, customer_id: str, invoice_ids: list[str], subject: str, body: str,
                     action: str | None, tone: str, review_reason: str, source_id: str = "") -> StoredDraft:
        email = self.contact_email(customer_id)
        if email is None:
            raise ValueError(f"No test-inbox contact is configured for {customer_id}.")
        draft = DraftMessage(
            customer_id=customer_id, invoice_ids=invoice_ids, tone=tone, subject=subject,
            body=body, to_email=email, action=ActionType(action) if action else None,
            source_id=source_id, review_reason=review_reason)
        ids = tuple(invoice_ids)
        if ids and len(ids) == len(set(ids)) and all(i.strip() for i in ids) and (action or source_id.strip()):
            existing = self.drafts.find_pending_action(
                customer_id, ActionType(action) if action else None, ids, source_id)
            if existing is not None:  # covers 'pending' AND 'approved but not yet sent'
                raise DuplicateDraftError(f"A draft for this action is already waiting (draft {existing.draft_id}).")
        return self.drafts.save_draft(draft)

    def _template(self, account: dict[str, Any], action: str) -> tuple[str, str]:
        rows = [i for i in account["_open"] if i["days_overdue"] > 0]
        lines = "\n".join(
            f"- Invoice {i['invoice_number']} ({i['invoice_id']}): {i['currency']} "
            f"{_s(i['amount_outstanding'])}, due {i['due_date']}, {i['days_overdue']} days overdue"
            for i in rows)
        name = account["customer_name"]
        if action == "reminder":
            subject = f"Payment reminder: {len(rows)} overdue invoice(s)"
            opening = "This is a friendly reminder that the following invoice(s) are past their due date."
            closing = "If payment has already been made, please share the payment reference so we can reconcile."
        elif action == "firm_reminder":
            subject = f"Second notice: overdue invoice(s) for {name}"
            opening = "We have not yet received payment for the following overdue invoice(s) despite our earlier reminder."
            closing = "Please arrange payment within 7 days or contact us if there is a billing question."
        else:
            subject = f"Escalation: seriously overdue invoice(s) for {name}"
            opening = "The following invoice(s) are seriously overdue and are being escalated for management attention."
            closing = "Please contact accounts receivable urgently to agree a payment date."
        body = f"Dear {name} accounts payable team,\n\n{opening}\n\n{lines}\n\n{closing}\n\nRegards,\nBillGuard Accounts Receivable"
        return subject, body

    def sweep(self, as_of=None, customer_ids: list[str] | None = None, actor: str = "agent") -> dict[str, Any]:
        """Create pending drafts for accounts that need an action. Never sends anything."""
        built = self._build(self._as_of(as_of), customer_ids)
        created, skipped, escalations = [], 0, []
        for account in built["accounts"]:
            if customer_ids and account["customer_id"] not in customer_ids:
                continue
            action = account["next_action"]
            if action in ("human_review",):
                escalations.append({"customer_id": account["customer_id"], "reason": account["next_action_reason"]})
                continue
            if action not in ("reminder", "firm_reminder", "escalation"):
                if "waiting" in account["next_action_reason"] or "already waiting" in account["next_action_reason"]:
                    skipped += 1
                continue
            invoice_ids = [i["invoice_id"] for i in account["_open"] if i["days_overdue"] > 0]
            subject, body = self._template(account, action)
            try:
                stored = self.create_draft(account["customer_id"], invoice_ids, subject, body, action,
                                           TONES[action], account["next_action_reason"], source_id="daily-sweep")
            except DuplicateDraftError:
                skipped += 1  # already drafted: never repeat a collection action
                continue
            except ValueError as error:
                escalations.append({"customer_id": account["customer_id"], "reason": str(error)})
                continue
            created.append(stored.draft_id)
            self.repo.record_audit(actor, "collection_draft_created", "customer", account["customer_id"],
                                   {"draft_id": stored.draft_id, "action": action,
                                    "previous_status": "no_draft", "new_status": "pending"})
        return {"as_of_date": built["as_of"].isoformat(), "drafts_created": len(created),
                "skipped_already_done": skipped, "escalations": escalations, "draft_ids": created}

    def decide_draft(self, draft_id: str, owner_email: str, approve: bool, note: str | None, actor: str) -> dict[str, Any]:
        before = self.drafts.get_draft(draft_id)
        stored = self.drafts.approve(draft_id, owner_email) if approve else self.drafts.reject(draft_id, owner_email)
        self.repo.record_audit(actor, "draft_approved" if approve else "draft_rejected", "draft", draft_id,
                               {"customer_id": stored.draft.customer_id, "note": note,
                                "previous_status": api_status(before.draft.status.value),
                                "new_status": stored.draft.status.value, "approval_reference": draft_id})
        return self.draft_view(stored)

    def send_approved(self, draft_id: str, actor: str, provider=None, as_of=None) -> dict[str, Any]:
        """Send an OWNER-APPROVED draft through the configured email provider (simulated by default).

        The draft store refuses anything that is not approved. If the provider fails the draft stays
        approved (nothing is marked sent) and the failure is audited, so the owner can retry.
        """
        from app.services.email_provider import EmailMessage, SimulatedEmailProvider

        provider = provider or SimulatedEmailProvider()
        approved = self.drafts.get_approved_draft_for_sending(draft_id)
        result = provider.send(EmailMessage(approved.draft.to_email, approved.draft.subject, approved.draft.body, draft_id))
        if not result.ok:
            self.repo.record_audit(actor, "draft_send_failed", "draft", draft_id,
                                   {"provider": result.provider, "status": result.status, "error": result.error,
                                    "previous_status": "approved", "new_status": "approved"})
            raise EmailDeliveryError(f"Sending failed ({result.error}); the draft is still approved and can be retried.")
        sent_on = self._as_of(as_of)
        if approved.draft.action is not None:
            self.tracker.record_completed_actions(approved.draft.customer_id, approved.draft.invoice_ids,
                                                  approved.draft.action, sent_on)
        stored = self.drafts.mark_sent(draft_id)
        action = "draft_simulated_send" if result.provider == "simulated" else "draft_sent"
        self.repo.record_audit(actor, action, "draft", draft_id,
                               {"to": approved.draft.to_email, "provider": result.provider, "delivery_status": result.status,
                                "message_id": result.message_id,
                                "delivery": "simulated_test_inbox" if result.provider == "simulated" else result.provider,
                                "previous_status": "approved", "new_status": "sent", "approval_reference": draft_id})
        return self.draft_view(stored)

    def simulate_send(self, draft_id: str, actor: str, as_of=None) -> dict[str, Any]:
        """Mock delivery to the test inbox: records the completed step, sends nothing real."""
        return self.send_approved(draft_id, actor, None, as_of)

    # --------------------------------------------------------------- replies
    def _paid_in_full(self, invoice_id: str, as_of: date) -> bool | None:
        status = self.invoice_status(invoice_id, as_of)
        return None if status is None else status["paid"]

    def _reply_view(self, row: dict[str, Any], as_of: date) -> dict[str, Any]:
        result = classify(row["body"])
        suspicious = scan_record({"subject": row.get("subject", ""), "body": row["body"]})
        if suspicious:  # never auto-act on a message that tries to instruct the system
            result = {"category": "other", "promised_date": None, "dispute_reason": None, "confidence": 0.0,
                      "summary": "Instruction-like text found (" + ", ".join(suspicious) + "); owner review needed."}
        category = result["category"]
        verified = None
        note = ""
        action = "owner_review"
        if category == "already_paid":
            verified = self._paid_in_full(row["invoice_id"], as_of)
            note = ("Payment confirmed in payment records." if verified
                    else "No full payment found in payment records; do not mark as paid.")
            action = "mark_payment_verified" if verified else "owner_review_payment_not_found"
        elif category == "promise_to_pay":
            action = "track_promise_and_wait"
            note = f"Promise to pay by {result['promised_date'].isoformat()}."
        elif category == "dispute":
            action = "send_to_prebill_recheck"
            note = "Collection reminders paused; Pre-Bill will recheck the invoice."
        elif category == "query":
            action = "draft_reply_for_owner_approval"
        processed = self.tracker.has_processed_reply(row["customer_id"], row["reply_id"])
        return {"reply_id": row["reply_id"], "customer_id": row["customer_id"],
                "customer_name": row.get("customer_name", row["customer_id"]),
                "invoice_id": row["invoice_id"], "received_date": row["received_date"],
                "subject": row["subject"], "body": row["body"], "category": category,
                "promised_date": result["promised_date"].isoformat() if result["promised_date"] else None,
                "dispute_reason": result["dispute_reason"], "payment_verified": verified,
                "verification_note": note, "recommended_action": action, "classifier": "rules",
                "needs_human_review": category in ("other",) or result["confidence"] < 0.8,
                "processed": processed, "summary": result["summary"]}

    def list_replies(self, customer_id: str | None = None, category: str | None = None, as_of=None) -> dict[str, Any]:
        as_of_date = self._as_of(as_of)
        with self.repo.connection() as conn:
            rows = [dict(r) for r in conn.execute(
                """SELECT r.*,c.customer_name FROM customer_replies r
                LEFT JOIN customers c ON c.customer_id=r.customer_id ORDER BY r.received_date DESC,r.reply_id""")]
        items = [self._reply_view(r, as_of_date) for r in rows
                 if date.fromisoformat(r["received_date"]) <= as_of_date]
        if customer_id:
            items = [i for i in items if i["customer_id"] == customer_id]
        if category:
            items = [i for i in items if i["category"] == category]
        return {"items": items, "count": len(items)}

    def process_reply(self, reply_id: str, prebill_recheck, actor: str, as_of=None) -> dict[str, Any] | None:
        as_of_date = self._as_of(as_of)
        with self.repo.connection() as conn:
            row = conn.execute(
                """SELECT r.*,c.customer_name FROM customer_replies r
                LEFT JOIN customers c ON c.customer_id=r.customer_id WHERE reply_id=?""", (reply_id,)).fetchone()
        if row is None:
            return None
        row = dict(row)
        view = self._reply_view(row, as_of_date)
        if view["processed"]:
            return {"reply": view, "state_changes": [], "draft_id": None}
        changes: list[str] = []
        draft_id = None
        cid, inv = row["customer_id"], row["invoice_id"]
        category = view["category"]
        if category == "promise_to_pay" and view["promised_date"]:
            try:
                if self.tracker.record_promise(cid, inv, date.fromisoformat(view["promised_date"])):
                    changes.append(f"Recorded promise to pay {inv} by {view['promised_date']}")
            except ActivePromiseConflictError:
                changes.append("An active promise already exists; owner review needed")
        elif category == "dispute":
            if self.tracker.record_dispute(cid, inv):
                changes.append(f"Opened dispute on {inv}; reminders paused")
            result = prebill_recheck(inv)
            changes.append(f"Pre-Bill recheck of {inv}: {result.get('decision', 'unknown')}")
        elif category == "already_paid":
            if view["payment_verified"]:
                self.tracker.clear_promise(cid, inv)
                changes.append(f"Payment for {inv} verified in records")
            else:
                changes.append(f"Payment for {inv} NOT found in records; owner review needed")
        elif category == "query":
            subject = f"Re: {row['subject'].removeprefix('Re: ')}"
            body = (f"Dear {row.get('customer_name', 'customer')} accounts payable team,\n\n"
                    f"Thank you for your message about invoice {inv}. Our accounts receivable team will "
                    "respond with the requested information through our verified channel shortly.\n\n"
                    "Regards,\nBillGuard Accounts Receivable")
            try:
                stored = self.create_draft(cid, [inv], subject, body, None, "polite",
                                           f"Draft reply to customer query {reply_id}", source_id=reply_id)
            except DuplicateDraftError as error:
                stored = None
                changes.append(str(error))
            if stored is not None:
                draft_id = stored.draft_id
                changes.append(f"Created reply draft {draft_id} for owner approval")
        else:
            changes.append("Could not classify; left for owner review")
        if category != "other":
            self.tracker.record_processed_reply(cid, reply_id)
        self.repo.record_audit(actor, "customer_reply_processed", "customer", cid,
                               {"reply_id": reply_id, "category": category, "invoice_id": inv,
                                "changes": changes, "previous_status": "unprocessed",
                                "new_status": "processed" if category != "other" else "needs_review"})
        return {"reply": self._reply_view(row, as_of_date), "state_changes": changes, "draft_id": draft_id}

    # --------------------------------------------------------------- dashboard
    def performance(self, as_of: date) -> dict[str, Any]:
        data = self._load(as_of)
        cutoff = as_of - timedelta(days=30)
        recent = [p for p in data["payments"]
                  if cutoff < date.fromisoformat(p["paid_at"][:10]) <= as_of]
        due = {i["invoice_id"]: date.fromisoformat(i["due_date"]) for i in data["invoices"]}
        counted = [p for p in data["payments"] if p["invoice_id"] in due
                   and date.fromisoformat(p["paid_at"][:10]) <= as_of]
        on_time = sum(1 for p in counted if date.fromisoformat(p["paid_at"][:10]) <= due[p["invoice_id"]])
        with self.repo.connection() as conn:
            customers = [r["customer_id"] for r in conn.execute("SELECT customer_id FROM customers")]
        promises = sum(1 for c in customers if self.tracker.get_state(c).promise_date)
        return {"collected_last_30d": _s(sum((D(p["amount"]) for p in recent), D(0))),
                "payments_last_30d": len(recent),
                "on_time_rate": round(on_time / len(counted), 4) if counted else 0.0,
                "promises_open": promises, "drafts_pending": len(self.drafts.list_pending())}
