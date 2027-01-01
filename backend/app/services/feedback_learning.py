"""Owner feedback on validation results, and a safe, human-approved learning loop.

How it works (beginner summary)
-------------------------------
1. BillGuard validates an invoice. Every run is stored in ``validation_results``.
2. A human owner reviews it and records *feedback*: the rule was right
   (``confirmed_discrepancy``), the rule was wrong (``false_positive``), or BillGuard
   missed something (``missed_issue``). Feedback is append-only history.
3. ``generate_proposals`` looks for repeated patterns and creates *pending proposals*:
   - ``evaluation_example``: owner-labelled cases that could join the regression test set;
   - ``rule_review``: "a human should look at this rule" (never an automatic rule edit).
4. ``evaluate_proposal`` replays the evidence through the current rules engine on this
   machine. No Azure or model call is made.
5. Only a signed-in human owner can approve or reject. The agent cannot approve its own
   proposals, and a proposal that could weaken validation needs an extra, explicit
   acknowledgement. Approval is recorded in the audit trail.

Important safety limit: approving a proposal never edits the rules engine, a model or a
threshold by itself. It records the decision and exposes approved labelled examples so a
developer can add them to the regression tests. Nothing here releases an invoice or sends
an email.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from agents.prebill.rules_engine import SEVERITY
from app.database.dialect import INTEGRITY_ERRORS
from app.services.repository import Repository

logger = logging.getLogger("billguard.feedback")

FEEDBACK_TYPES = ("confirmed_discrepancy", "false_positive", "missed_issue")
KNOWN_RULE_CODES = frozenset(SEVERITY)  # the 13 rule codes the engine can produce
MAX_NOTE_LENGTH = 500
MIN_WEAKENING_NOTE_LENGTH = 10
SYSTEM_ACTOR = "system:feedback-analyzer"
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# --------------------------------------------------------------------------- errors
class FeedbackError(ValueError):
    """Base class: the request was understood but cannot be accepted."""


class FeedbackNotFoundError(FeedbackError):
    """The invoice, validation or proposal does not exist."""


class FeedbackValidationError(FeedbackError):
    """The feedback does not match the validation it points at."""


class DuplicateFeedbackError(FeedbackError):
    """The same owner already gave this feedback for this validation."""


class ProposalStateError(FeedbackError):
    """The proposal is not in a state that allows this action."""


class ApprovalNotAllowedError(FeedbackError):
    """The caller may not decide this proposal (for example, the agent itself)."""


# --------------------------------------------------------------------------- settings
def _int_env(name: str, default: int) -> int:
    """Read a positive integer setting; a bad value falls back to the safe default."""
    raw = os.getenv(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        logger.warning("Ignoring invalid %s; using the default %s", name, default)
        return default
    return value if value > 0 else default


def _ratio_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        logger.warning("Ignoring invalid %s; using the default %s", name, default)
        return default
    return value if 0 < value <= 1 else default


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _clean_note(note: str | None) -> str | None:
    """Trim the note and remove control characters; refuse notes that are too long."""
    if note is None:
        return None
    cleaned = _CONTROL_CHARS.sub("", note).strip()
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise FeedbackValidationError(f"The note must be at most {MAX_NOTE_LENGTH} characters.")
    return cleaned or None


class FeedbackLearningService:
    """Stores owner feedback and manages human-approved learning proposals."""

    def __init__(
        self,
        repository: Repository,
        *,
        min_evidence: int | None = None,
        false_positive_ratio: float | None = None,
        baseline_runner: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.repository = repository
        # How many owner answers a pattern needs before a proposal is made.
        self.min_evidence = min_evidence or _int_env("LEARNING_MIN_EVIDENCE", 3)
        # Share of "false positive" answers (0-1) that triggers a rule-review proposal.
        self.false_positive_ratio = false_positive_ratio or _ratio_env(
            "LEARNING_FALSE_POSITIVE_RATIO", 0.5
        )
        # Replaced in tests; the default scores the rules on the labelled sample dataset.
        self._baseline_runner = baseline_runner or _default_baseline

    # ------------------------------------------------------------------ feedback
    def record_feedback(
        self,
        *,
        invoice_id: str,
        feedback_type: str,
        rule_code: str,
        owner: str,
        validation_id: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Store one owner answer about one validation and return the saved row.

        The validation must belong to the invoice, and the rule code must make sense for
        the feedback type, so feedback can never point at the wrong record.
        """
        if feedback_type not in FEEDBACK_TYPES:
            raise FeedbackValidationError(f"feedback_type must be one of {', '.join(FEEDBACK_TYPES)}.")
        if rule_code not in KNOWN_RULE_CODES:
            raise FeedbackValidationError("Unknown rule_code.")
        if not owner:
            raise ApprovalNotAllowedError("Feedback must come from an identified owner.")
        note = _clean_note(note)

        with self.repository.connection() as conn:
            validation = self._find_validation(conn, invoice_id, validation_id)
            flagged = {v.get("code") for v in json.loads(validation["result_json"]).get("variances", [])}
            if feedback_type in ("confirmed_discrepancy", "false_positive") and rule_code not in flagged:
                raise FeedbackValidationError(
                    "That rule was not flagged in this validation; use missed_issue instead."
                )
            if feedback_type == "missed_issue" and rule_code in flagged:
                raise FeedbackValidationError(
                    "That rule was already flagged; use confirmed_discrepancy instead."
                )
            feedback_id = str(uuid4())
            try:
                conn.execute(
                    """INSERT INTO validation_feedback(
                    feedback_id, validation_id, invoice_id, feedback_type, rule_code,
                    note, owner, created_at) VALUES(?,?,?,?,?,?,?,?)""",
                    (feedback_id, validation["validation_id"], invoice_id, feedback_type,
                     rule_code, note, owner, _now()),
                )
            except INTEGRITY_ERRORS as error:
                raise DuplicateFeedbackError(
                    "You already gave this feedback for this validation."
                ) from error
            # The audit entry holds ids only. The free-text note is not copied into it.
            Repository._audit(
                conn, owner, "validation_feedback_recorded", "invoice", invoice_id,
                {"feedback_id": feedback_id, "validation_id": validation["validation_id"],
                 "feedback_type": feedback_type, "rule_code": rule_code},
            )
        return self.get_feedback(feedback_id)

    @staticmethod
    def _find_validation(conn: Any, invoice_id: str, validation_id: str | None) -> Any:
        if validation_id:
            row = conn.execute(
                "SELECT validation_id, invoice_id, result_json FROM validation_results WHERE validation_id=?",
                (validation_id,),
            ).fetchone()
            if row is None:
                raise FeedbackNotFoundError("Validation not found.")
            if row["invoice_id"] != invoice_id:
                raise FeedbackValidationError("That validation belongs to a different invoice.")
            return row
        row = conn.execute(
            """SELECT validation_id, invoice_id, result_json FROM validation_results
            WHERE invoice_id=? ORDER BY created_at DESC LIMIT 1""",
            (invoice_id,),
        ).fetchone()
        if row is None:
            raise FeedbackNotFoundError("This invoice has no validation result yet.")
        return row

    def get_feedback(self, feedback_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            row = conn.execute(
                "SELECT * FROM validation_feedback WHERE feedback_id=?", (feedback_id,)
            ).fetchone()
        if row is None:
            raise FeedbackNotFoundError("Feedback not found.")
        return dict(row)

    def list_feedback(
        self, *, invoice_id: str | None = None, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM validation_feedback"
        params: list[Any] = []
        if invoice_id:
            query += " WHERE invoice_id=?"
            params.append(invoice_id)
        query += " ORDER BY created_at DESC, feedback_id LIMIT ? OFFSET ?"
        params += [limit, offset]
        with self.repository.connection() as conn:
            return [dict(row) for row in conn.execute(query, params).fetchall()]

    # ------------------------------------------------------------------ proposals
    def generate_proposals(self) -> list[dict[str, Any]]:
        """Look for repeated owner feedback and create new *pending* proposals.

        Running it again without new feedback creates nothing (the fingerprint is unique).
        """
        by_rule: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
        for row in self.list_feedback(limit=100000):
            by_rule[row["rule_code"]][row["feedback_type"]].append(row)

        drafts: list[dict[str, Any]] = []
        for rule_code, groups in sorted(by_rule.items()):
            confirmed = groups.get("confirmed_discrepancy", [])
            false_pos = groups.get("false_positive", [])
            missed = groups.get("missed_issue", [])
            answered = len(confirmed) + len(false_pos)

            if len(false_pos) >= self.min_evidence and len(false_pos) / answered >= self.false_positive_ratio:
                drafts.append(self._draft(
                    "rule_review", rule_code, weakens=True, rows=false_pos,
                    counts={"false_positive": len(false_pos), "confirmed": len(confirmed)},
                    title=f"Review rule '{rule_code}': owners often mark it a false positive",
                    rationale=(
                        f"Owners marked '{rule_code}' as a false positive {len(false_pos)} time(s) "
                        f"out of {answered} answered. A person should check whether the rule is too "
                        "strict. This is advice only; no rule is changed automatically."
                    ),
                ))
            if len(missed) >= self.min_evidence:
                drafts.append(self._draft(
                    "rule_review", rule_code, weakens=False, rows=missed,
                    counts={"missed": len(missed)},
                    title=f"Review rule '{rule_code}': owners report issues BillGuard missed",
                    rationale=(
                        f"Owners reported {len(missed)} missed '{rule_code}' issue(s). A person should "
                        "check whether the rule needs to catch more cases."
                    ),
                ))
            if answered >= self.min_evidence:
                drafts.append(self._draft(
                    "evaluation_example", rule_code, weakens=False,
                    rows=confirmed + false_pos,
                    counts={"confirmed": len(confirmed), "false_positive": len(false_pos)},
                    title=f"Add owner-labelled '{rule_code}' cases to the regression examples",
                    rationale=(
                        f"{answered} owner-labelled case(s) for '{rule_code}' can be added to the "
                        "evaluation examples so future rule changes are tested against them."
                    ),
                ))

        created: list[dict[str, Any]] = []
        for draft in drafts:
            saved = self._insert_proposal(draft)
            if saved is not None:
                created.append(saved)
        return created

    @staticmethod
    def _draft(kind: str, rule_code: str, *, weakens: bool,
               rows: list[dict[str, Any]], counts: dict[str, int], title: str,
               rationale: str) -> dict[str, Any]:
        """Build one proposal (not saved yet). Evidence holds ids and counts only."""
        ids = sorted(row["feedback_id"] for row in rows)
        fingerprint = hashlib.sha256(f"{kind}|{rule_code}|{','.join(ids)}".encode()).hexdigest()
        return {
            "fingerprint": fingerprint, "kind": kind, "rule_code": rule_code,
            "title": title, "rationale": rationale, "weakens_validation": int(weakens),
            "evidence": {  # ids and counts only: no customer names, amounts or note text
                "feedback_ids": ids,
                "invoice_ids": sorted({row["invoice_id"] for row in rows}),
                "counts": counts,
            },
        }

    def _insert_proposal(self, draft: dict[str, Any]) -> dict[str, Any] | None:
        proposal_id = str(uuid4())
        try:
            with self.repository.connection() as conn:
                conn.execute(
                    """INSERT INTO learning_proposals(
                    proposal_id, fingerprint, kind, rule_code, title, rationale,
                    weakens_validation, evidence_json, proposed_by, created_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (proposal_id, draft["fingerprint"], draft["kind"], draft["rule_code"],
                     draft["title"], draft["rationale"], draft["weakens_validation"],
                     json.dumps(draft["evidence"]), SYSTEM_ACTOR, _now()),
                )
                Repository._audit(
                    conn, SYSTEM_ACTOR, "learning_proposal_created", "learning_proposal",
                    proposal_id, {"kind": draft["kind"], "rule_code": draft["rule_code"]},
                )
        except INTEGRITY_ERRORS:
            return None  # this exact proposal already exists
        return self.get_proposal(proposal_id)

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            row = conn.execute(
                "SELECT * FROM learning_proposals WHERE proposal_id=?", (proposal_id,)
            ).fetchone()
        if row is None:
            raise FeedbackNotFoundError("Proposal not found.")
        proposal = dict(row)
        proposal["evidence"] = json.loads(proposal.pop("evidence_json"))
        evaluation = proposal.pop("evaluation_json")
        proposal["evaluation"] = json.loads(evaluation) if evaluation else None
        proposal["weakens_validation"] = bool(proposal["weakens_validation"])
        return proposal

    def list_proposals(self, *, status: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        query, params = "SELECT proposal_id FROM learning_proposals", []
        if status:
            query += " WHERE status=?"
            params.append(status)
        query += " ORDER BY created_at DESC, proposal_id LIMIT ? OFFSET ?"
        params += [limit, offset]
        with self.repository.connection() as conn:
            ids = [row["proposal_id"] for row in conn.execute(query, params).fetchall()]
        return [self.get_proposal(proposal_id) for proposal_id in ids]

    # ------------------------------------------------------------------ evaluation
    def evaluate_proposal(self, proposal_id: str) -> dict[str, Any]:
        """Replay the proposal's evidence through the current rules (local, no Azure).

        The result is stored on the proposal. ``passed`` means the evidence is consistent
        and the baseline score was recorded, not that a rule change is safe.
        """
        from agents.prebill.context import add_related_invoices  # local import: heavy module
        from agents.prebill.rules_engine import evaluate

        proposal = self.get_proposal(proposal_id)
        if proposal["status"] != "pending":
            raise ProposalStateError("Only pending proposals can be evaluated.")

        feedback = {f["feedback_id"]: f for f in self.list_feedback(limit=100000)}
        replayed, problems = [], []
        for feedback_id in proposal["evidence"]["feedback_ids"]:
            row = feedback.get(feedback_id)
            record = self.repository.get_invoice(row["invoice_id"]) if row else None
            if row is None or record is None:
                problems.append(f"evidence {feedback_id} no longer resolves to an invoice")
                continue
            result = evaluate(add_related_invoices(self.repository, record))
            still_flagged = row["rule_code"] in {v["code"] for v in result["variances"]}
            replayed.append({
                "feedback_id": feedback_id, "feedback_type": row["feedback_type"],
                "rule_code": row["rule_code"], "rule_flags_it_today": still_flagged,
            })
        try:
            baseline = self._baseline_runner()
        except (OSError, KeyError, ValueError) as error:  # missing/bad sample dataset files
            logger.error("Baseline evaluation failed: %s", type(error).__name__)
            baseline = None
            problems.append("baseline dataset evaluation could not run")

        status = "passed" if replayed and not problems else "failed"
        report = {
            "evaluated_at": _now(), "replayed_cases": replayed, "problems": problems,
            "baseline": _summarise_baseline(baseline),
            "note": "Rules are unchanged by this proposal; the baseline is the score any "
                    "future rule change must not lower.",
        }
        with self.repository.connection() as conn:
            conn.execute(
                "UPDATE learning_proposals SET evaluation_json=?, evaluation_status=? "
                "WHERE proposal_id=? AND status='pending'",
                (json.dumps(report), status, proposal_id),
            )
            Repository._audit(conn, SYSTEM_ACTOR, "learning_proposal_evaluated",
                              "learning_proposal", proposal_id, {"evaluation_status": status})
        return self.get_proposal(proposal_id)

    # ------------------------------------------------------------------ decisions
    def approve_proposal(
        self, proposal_id: str, *, owner: str, note: str | None = None,
        acknowledge_weakening: bool = False,
    ) -> dict[str, Any]:
        """Approve a proposal. Caller must already have proved the owner is a human."""
        proposal = self._require_decidable(proposal_id, owner)
        if proposal["evaluation_status"] != "passed":
            raise ProposalStateError("Run a passing evaluation before approving.")
        note = _clean_note(note)
        if proposal["weakens_validation"] and (
            not acknowledge_weakening or len(note or "") < MIN_WEAKENING_NOTE_LENGTH
        ):
            raise ProposalStateError(
                "This proposal could make validation more lenient. Confirm "
                "acknowledge_weakening and give a reason of at least "
                f"{MIN_WEAKENING_NOTE_LENGTH} characters."
            )
        return self._decide(proposal_id, owner, "approved", note)

    def reject_proposal(self, proposal_id: str, *, owner: str, note: str | None = None) -> dict[str, Any]:
        self._require_decidable(proposal_id, owner)
        return self._decide(proposal_id, owner, "rejected", _clean_note(note))

    def _require_decidable(self, proposal_id: str, owner: str) -> dict[str, Any]:
        proposal = self.get_proposal(proposal_id)
        if not owner or owner == proposal["proposed_by"] or owner.startswith(("system:", "agent")):
            raise ApprovalNotAllowedError("A proposal cannot be decided by the agent that made it.")
        if proposal["status"] != "pending":
            raise ProposalStateError(f"Proposal is already {proposal['status']}.")
        return proposal

    def _decide(self, proposal_id: str, owner: str, status: str, note: str | None) -> dict[str, Any]:
        with self.repository.connection() as conn:
            # "AND status='pending'" makes two simultaneous decisions safe: only one wins.
            cursor = conn.execute(
                """UPDATE learning_proposals SET status=?, decided_by=?, decided_at=?, decision_note=?
                WHERE proposal_id=? AND status='pending'""",
                (status, owner, _now(), note, proposal_id),
            )
            if cursor.rowcount == 0:
                raise ProposalStateError("Proposal was already decided.")
            Repository._audit(conn, owner, f"learning_proposal_{status}", "learning_proposal",
                              proposal_id, {"status": status})
        return self.get_proposal(proposal_id)

    def approved_examples(self) -> list[dict[str, Any]]:
        """Owner-approved labelled cases, ready to add to the regression examples."""
        examples = []
        feedback = {f["feedback_id"]: f for f in self.list_feedback(limit=100000)}
        for proposal in self.list_proposals(status="approved", limit=1000):
            if proposal["kind"] != "evaluation_example":
                continue
            for feedback_id in proposal["evidence"]["feedback_ids"]:
                row = feedback.get(feedback_id)
                if row:
                    examples.append({
                        "proposal_id": proposal["proposal_id"], "feedback_id": feedback_id,
                        "invoice_id": row["invoice_id"], "rule_code": row["rule_code"],
                        "rule_should_flag": row["feedback_type"] == "confirmed_discrepancy",
                    })
        return examples


def _default_baseline() -> dict[str, Any]:
    """Score the rules engine on the labelled sample dataset (local, deterministic)."""
    from app.config import DATA_DIR
    from scripts.evaluate_prebill import run

    return run(Path(DATA_DIR))


def _summarise_baseline(baseline: dict[str, Any] | None) -> dict[str, Any] | None:
    if baseline is None:
        return None
    keys = ("invoices_evaluated", "defect_detection_rate", "false_flag_rate", "variance_accuracy")
    return {key: baseline.get(key) for key in keys}
