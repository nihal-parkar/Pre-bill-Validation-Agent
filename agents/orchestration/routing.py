"""Deterministic request router: decides which specialist handles a request."""

from __future__ import annotations

import re

PREBILL = "prebill"
COLLECTIONS = "collections"
REPLIES = "customer_replies"
UNKNOWN = "unknown"

# (route, pattern, weight). Several signals are added up per route; a single stray keyword is
# not enough to pick an agent when another route has comparable evidence.
_SIGNALS = [
    (REPLIES, re.compile(r"\b(dispute[sd]?|already paid|promis\w*)\b", re.I), 3),
    (REPLIES, re.compile(r"\b(repl(y|ies|ied)|customer (said|wrote|email\w*))\b|\bR-?\d{2,}\b", re.I), 2),
    (COLLECTIONS, re.compile(r"\b(overdue|ageing|aging|dso|collections?|remind(er)?s?|outstanding|escalat\w*|sweep|payment history)\b", re.I), 2),
    (PREBILL, re.compile(r"\b(validate|validation|pre-?bill|purchase order|po|price|quantity|freight|acceptance|duplicate|variance|release)\b", re.I), 2),
    (PREBILL, re.compile(r"\bINV-\d+\b", re.I), 1),  # an invoice id appears in every kind of request: weak signal
]
AMBIGUITY_RATIO = 0.8
APPROVAL_REQUEST = re.compile(r"\b(approve|reject|release it|send (it|the)|send message)\b", re.I)


def route(request: str) -> dict:
    """Pick a workflow by weighted keyword evidence.

    Returns {"route", "refused", "reason", "scores", "candidates"}. Requests to approve/send are refused:
    owners do that in the UI. If two workflows have similar evidence the route is UNKNOWN and the caller
    should ask the user (no agent is started on a guess).
    """
    text = request.strip()
    if not text:
        return {"route": UNKNOWN, "refused": False, "reason": "Empty request.", "scores": {}, "candidates": []}
    if APPROVAL_REQUEST.search(text):
        return {"route": UNKNOWN, "refused": True, "scores": {}, "candidates": [],
                "reason": "Agents cannot approve, reject, release or send. The owner does this in the Approval Center."}
    scores: dict[str, int] = {}
    for name, pattern, weight in _SIGNALS:
        hits = len({m.group(0).lower() for m in pattern.finditer(text)})
        if hits:
            scores[name] = scores.get(name, 0) + hits * weight
    if not scores:
        return {"route": UNKNOWN, "refused": False, "scores": {}, "candidates": [],
                "reason": "No specialist matched; ask the user to clarify."}
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    top_name, top = ranked[0]
    close = [name for name, score in ranked if score >= top * AMBIGUITY_RATIO]
    if len(close) > 1:
        return {"route": UNKNOWN, "refused": False, "scores": scores, "candidates": close,
                "reason": "The request could belong to more than one workflow (" + ", ".join(close)
                          + "); ask the user which one they mean."}
    return {"route": top_name, "refused": False, "scores": scores, "candidates": [top_name],
            "reason": f"Matched {top_name} keywords."}
