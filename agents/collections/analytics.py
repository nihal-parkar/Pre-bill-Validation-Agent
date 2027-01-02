"""Deterministic Collections analytics: ageing, DSO, risk and priority (pure Python).

These functions sit beside the LLM sweep agent and never replace it. They give the
dashboard and the no-model demo a reproducible answer, and they use the same bucket
rules as ``checker.py`` so both agree. All money uses ``Decimal``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable

CENT = Decimal("0.01")
ESCALATION_THRESHOLD_DAYS = 60  # same as policy.py


def money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def ageing_bucket(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    if days_overdue <= 90:
        return "61-90"
    return "90+"


def days_overdue(due_date: date, as_of: date) -> int:
    return (as_of - due_date).days


def dso_days(total_outstanding: Decimal, credit_sales_365d: Decimal) -> Decimal:
    """DSO = outstanding / credit sales over 365 days x 365 (0.00 with no sales)."""
    if credit_sales_365d <= 0:
        return Decimal("0.00")
    return (total_outstanding / credit_sales_365d * 365).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class OpenInvoice:
    invoice_id: str
    customer_id: str
    due_date: date
    outstanding: Decimal


def risk_score(
    oldest_days_overdue: int,
    overdue_amount: Decimal,
    total_outstanding: Decimal,
    historical_avg_days_to_pay: int,
    dispute_open: bool,
    missed_promise: bool,
) -> int:
    """0 (low) to 100 (high). Documented, weighted and fully deterministic.

    * up to 50 points: how old the oldest overdue invoice is (120+ days = full)
    * up to 25 points: share of the balance that is overdue
    * up to 15 points: customer's historical days-to-pay (90+ = full)
    * 5 points for an open dispute, 5 points for a missed promise-to-pay
    """
    age = Decimal(min(max(oldest_days_overdue, 0), 120)) / 120 * 50
    share = (overdue_amount / total_outstanding * 25) if total_outstanding > 0 else Decimal(0)
    history = Decimal(min(max(historical_avg_days_to_pay, 0), 90)) / 90 * 15
    extra = (5 if dispute_open else 0) + (5 if missed_promise else 0)
    return int(min(100, (age + share + history + extra).to_integral_value(ROUND_HALF_UP)))


def risk_level(score: int) -> str:
    return "high" if score >= 60 else "medium" if score >= 30 else "low"


def next_action(
    oldest_days_overdue: int,
    steps_taken: Iterable[str],
    overdue_invoice_ids: Iterable[str],
    dispute_open: bool,
    promise_date: date | None,
    as_of: date,
    pending_draft: bool = False,
) -> tuple[str, str]:
    """Return (action, reason). Never repeats a completed step.

    Actions: none | reminder | firm_reminder | escalation | human_review.
    """
    overdue_ids = list(overdue_invoice_ids)
    if not overdue_ids:
        return "none", "No invoice is overdue."
    if dispute_open:
        return "human_review", "A dispute is open; reminders are paused until Pre-Bill review is resolved."
    if promise_date is not None:
        if promise_date >= as_of:
            return "none", f"Customer promised payment by {promise_date.isoformat()}; waiting."
        return "human_review", f"Promised payment date {promise_date.isoformat()} passed without payment (missed promise)."
    if pending_draft:
        return "none", "A draft is already waiting for owner approval."
    steps = set(steps_taken)

    def done(action: str) -> bool:
        return all(f"{inv}:{action}" in steps for inv in overdue_ids)

    if oldest_days_overdue >= ESCALATION_THRESHOLD_DAYS:
        if done("escalation"):
            return "human_review", "Escalation already sent; owner should decide next step."
        return "escalation", f"Oldest invoice is {oldest_days_overdue} days overdue (>= {ESCALATION_THRESHOLD_DAYS})."
    if not done("reminder"):
        return "reminder", "Overdue and no reminder has been completed yet."
    if not done("firm_reminder"):
        return "firm_reminder", "Reminder already sent; send a firm reminder."
    return "escalation", "Reminder and firm reminder already completed; escalate."
