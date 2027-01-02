"""Deterministic customer-reply classifier (keyword/pattern rules, no model).

Used when no model is configured, and as a cheap second opinion. Anything it cannot
place confidently is returned as ``other`` so a person reviews it. It only extracts
facts that are literally in the text (a payment date, a dispute reason).
"""

from __future__ import annotations

import re
from datetime import date

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], 1)}

DISPUTE = re.compile(
    r"\b(dispute|disputed|cannot pay|can't pay|do(?:es)? not match|doesn't match|"
    r"is wrong|incorrect|overcharged|charged|more than we received|not received)\b", re.I)
PAID = re.compile(
    r"\b(already paid|has been made|have paid|was paid|settled|payment (?:was|has been) (?:made|sent))\b", re.I)
PROMISE = re.compile(
    r"\b(will (?:pay|reach|release)|will be paid|payment .* (?:approved|will)|by\s+\d{1,2}\s+\w+)\b", re.I)
QUERY = re.compile(r"\b(resend|copy of|bank details|please share|could you|can you|clarif)\b", re.I)
DATE = re.compile(r"\b(\d{1,2})\s+(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{4})\b", re.I)
REASONS = [
    (re.compile(r"freight", re.I), "Freight charged although the contract includes freight"),
    (re.compile(r"price", re.I), "Price does not match the purchase order"),
    (re.compile(r"quantity|received", re.I), "Quantity billed exceeds quantity received"),
]


def extract_date(text: str) -> date | None:
    match = DATE.search(text)
    if not match:
        return None
    try:
        return date(int(match.group(3)), MONTHS[match.group(2).lower()], int(match.group(1)))
    except ValueError:
        return None


def classify(body: str) -> dict:
    """Return category, promised_date, dispute_reason, confidence and a summary."""
    text = body.strip()
    if DISPUTE.search(text):
        reason = next((label for rx, label in REASONS if rx.search(text)), "Customer disputes the invoice")
        return {"category": "dispute", "promised_date": None, "dispute_reason": reason,
                "confidence": 0.9, "summary": f"Dispute: {reason}."}
    if PAID.search(text):
        return {"category": "already_paid", "promised_date": None, "dispute_reason": None,
                "confidence": 0.9, "summary": "Customer states the invoice is already paid."}
    promised = extract_date(text)
    if promised and PROMISE.search(text):
        return {"category": "promise_to_pay", "promised_date": promised, "dispute_reason": None,
                "confidence": 0.9, "summary": f"Customer promises payment on {promised.isoformat()}."}
    if QUERY.search(text):
        return {"category": "query", "promised_date": None, "dispute_reason": None,
                "confidence": 0.85, "summary": "Customer asks a question."}
    return {"category": "other", "promised_date": None, "dispute_reason": None,
            "confidence": 0.3, "summary": "Could not classify confidently; owner review needed."}
