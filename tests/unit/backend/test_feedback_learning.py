"""Feedback and learning loop: service rules (local only, no Azure, no model calls)."""

import json
import sqlite3
from pathlib import Path

import pytest

from app.services.feedback_learning import (
    KNOWN_RULE_CODES,
    ApprovalNotAllowedError,
    DuplicateFeedbackError,
    FeedbackLearningService,
    FeedbackNotFoundError,
    FeedbackValidationError,
    ProposalStateError,
)
from app.services.orchestrator import PrebillOrchestrator
from app.services.repository import Repository

OWNER = "owner@example.test"
FAKE_BASELINE = {"invoices_evaluated": 10, "defect_detection_rate": 1.0,
                 "false_flag_rate": 0.0, "variance_accuracy": 1.0}


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    """A real repository with validated invoices, grouped by the rule code they trip."""
    root = Path(__file__).resolve().parents[3]
    repo = Repository(tmp_path_factory.mktemp("fb") / "fb.db")
    repo.seed_from_files(root / "data_improved")
    agent = PrebillOrchestrator(repo)
    by_code: dict[str, list[str]] = {}
    clean: list[str] = []
    for item in repo.list_invoices(limit=100000):
        result = agent.check_invoice(item["invoice_id"])
        codes = {v["code"] for v in result["variances"]}
        for code in codes:
            by_code.setdefault(code, []).append(item["invoice_id"])
        if not codes and len(clean) < 3:
            clean.append(item["invoice_id"])
    return repo, by_code, clean


@pytest.fixture()
def service(seeded):
    """Fresh feedback tables for every test, over the same validated invoices."""
    repo, _, _ = seeded
    with repo.connection() as conn:
        conn.execute("DELETE FROM validation_feedback")
        conn.execute("DELETE FROM learning_proposals")
    return FeedbackLearningService(repo, baseline_runner=lambda: dict(FAKE_BASELINE))


def three_invoices(seeded, code="price_mismatch"):
    return seeded[1][code][:3]


def test_feedback_is_linked_to_the_latest_validation_and_audited(seeded, service):
    repo = seeded[0]
    invoice = three_invoices(seeded)[0]
    saved = service.record_feedback(invoice_id=invoice, feedback_type="confirmed_discrepancy",
                                    rule_code="price_mismatch", owner=OWNER, note="  Price was wrong ")
    assert saved["validation_id"] == repo.get_latest_validation(invoice)["validation_id"]
    assert saved["note"] == "Price was wrong" and saved["owner"] == OWNER
    event = next(e for e in repo.list_audit(limit=20) if e["action"] == "validation_feedback_recorded")
    assert "Price was wrong" not in json.dumps(event["detail"])  # note text stays out of the audit


def test_feedback_cannot_point_at_another_invoices_validation(seeded, service):
    repo = seeded[0]
    first, second = three_invoices(seeded)[:2]
    other_validation = repo.get_latest_validation(second)["validation_id"]
    with pytest.raises(FeedbackValidationError):
        service.record_feedback(invoice_id=first, validation_id=other_validation,
                                feedback_type="confirmed_discrepancy", rule_code="price_mismatch", owner=OWNER)
    with pytest.raises(FeedbackNotFoundError):
        service.record_feedback(invoice_id=first, validation_id="does-not-exist",
                                feedback_type="confirmed_discrepancy", rule_code="price_mismatch", owner=OWNER)


def test_rule_code_must_match_the_feedback_type(seeded, service):
    invoice = three_invoices(seeded)[0]
    flagged = {v["code"] for v in seeded[0].get_latest_validation(invoice)["result"]["variances"]}
    not_flagged = next(code for code in sorted(KNOWN_RULE_CODES) if code not in flagged)
    with pytest.raises(FeedbackValidationError):  # the rule did not fire on this invoice
        service.record_feedback(invoice_id=invoice, feedback_type="false_positive",
                                rule_code=not_flagged, owner=OWNER)
    with pytest.raises(FeedbackValidationError):  # already flagged, so it was not "missed"
        service.record_feedback(invoice_id=invoice, feedback_type="missed_issue",
                                rule_code="price_mismatch", owner=OWNER)
    with pytest.raises(FeedbackValidationError):
        service.record_feedback(invoice_id=invoice, feedback_type="confirmed_discrepancy",
                                rule_code="made_up_rule", owner=OWNER)


def test_duplicate_feedback_is_rejected_and_stored_once(seeded, service):
    invoice = three_invoices(seeded)[0]
    args = dict(invoice_id=invoice, feedback_type="false_positive", rule_code="price_mismatch", owner=OWNER)
    service.record_feedback(**args)
    with pytest.raises(DuplicateFeedbackError):
        service.record_feedback(**args)
    assert len(service.list_feedback(invoice_id=invoice)) == 1
    # A different owner is a different opinion, not a duplicate.
    service.record_feedback(**{**args, "owner": "second.owner@example.test"})
    assert len(service.list_feedback(invoice_id=invoice)) == 2


def test_note_is_cleaned_and_length_limited(seeded, service):
    invoice = three_invoices(seeded)[0]
    saved = service.record_feedback(invoice_id=invoice, feedback_type="confirmed_discrepancy",
                                    rule_code="price_mismatch", owner=OWNER, note="ok\x00\x07 note")
    assert saved["note"] == "ok note"
    with pytest.raises(FeedbackValidationError):
        service.record_feedback(invoice_id=invoice, feedback_type="false_positive",
                                rule_code="price_mismatch", owner=OWNER, note="x" * 501)


def test_feedback_never_changes_the_stored_validation(seeded, service):
    repo = seeded[0]
    invoice = three_invoices(seeded)[0]
    before = repo.get_latest_validation(invoice)
    service.record_feedback(invoice_id=invoice, feedback_type="false_positive",
                            rule_code="price_mismatch", owner=OWNER)
    assert repo.get_latest_validation(invoice) == before
    assert repo.get_invoice_review_status(invoice) == before["decision"]


def _false_positive_feedback(service, seeded, count=3, start=0):
    for invoice in three_invoices(seeded)[start:start + count]:
        service.record_feedback(invoice_id=invoice, feedback_type="false_positive",
                                rule_code="price_mismatch", owner=OWNER, note="Customer agreed new price")


def test_proposals_need_enough_evidence_and_are_not_duplicated(seeded, service):
    _false_positive_feedback(service, seeded, count=2)
    assert service.generate_proposals() == []  # below LEARNING_MIN_EVIDENCE (3)
    _false_positive_feedback(service, seeded, count=1, start=2)  # the third answer arrives
    created = service.generate_proposals()
    kinds = sorted(p["kind"] for p in created)
    assert kinds == ["evaluation_example", "rule_review"]
    review = next(p for p in created if p["kind"] == "rule_review")
    assert review["weakens_validation"] is True and review["status"] == "pending"
    assert review["proposed_by"].startswith("system:")
    assert "Customer agreed" not in json.dumps(review)  # no note text, no customer data
    assert service.generate_proposals() == []  # same evidence: nothing new


def test_missed_issue_pattern_creates_a_non_weakening_review(seeded, service):
    repo, by_code, _ = seeded
    invoices = by_code["price_mismatch"][:3]
    for invoice in invoices:  # pretend a different rule was missed on three invoices
        flagged = {v["code"] for v in repo.get_latest_validation(invoice)["result"]["variances"]}
        missed = next(c for c in ("tax_mismatch", "wrong_due_date", "total_mismatch") if c not in flagged)
        service.record_feedback(invoice_id=invoice, feedback_type="missed_issue", rule_code=missed, owner=OWNER)
    proposals = service.generate_proposals()
    assert all(not p["weakens_validation"] for p in proposals)


def test_evaluation_replays_evidence_locally(seeded, service):
    _false_positive_feedback(service, seeded)
    proposal = next(p for p in service.generate_proposals() if p["kind"] == "rule_review")
    evaluated = service.evaluate_proposal(proposal["proposal_id"])
    assert evaluated["evaluation_status"] == "passed"
    assert len(evaluated["evaluation"]["replayed_cases"]) == 3
    assert evaluated["evaluation"]["baseline"]["defect_detection_rate"] == 1.0


def test_evaluation_fails_when_the_baseline_dataset_cannot_run(seeded):
    repo = seeded[0]
    def broken():
        raise OSError("sample dataset missing")
    broken_service = FeedbackLearningService(repo, baseline_runner=broken)
    with repo.connection() as conn:
        conn.execute("DELETE FROM validation_feedback")
        conn.execute("DELETE FROM learning_proposals")
    _false_positive_feedback(broken_service, seeded)
    proposal = broken_service.generate_proposals()[0]
    assert broken_service.evaluate_proposal(proposal["proposal_id"])["evaluation_status"] == "failed"


def _evaluated(service, seeded, kind):
    _false_positive_feedback(service, seeded)
    proposal = next(p for p in service.generate_proposals() if p["kind"] == kind)
    return service.evaluate_proposal(proposal["proposal_id"])


def test_approval_needs_a_passing_evaluation(seeded, service):
    _false_positive_feedback(service, seeded)
    proposal = next(p for p in service.generate_proposals() if p["kind"] == "evaluation_example")
    with pytest.raises(ProposalStateError):
        service.approve_proposal(proposal["proposal_id"], owner=OWNER)


def test_weakening_proposal_needs_acknowledgement_and_a_reason(seeded, service):
    proposal = _evaluated(service, seeded, "rule_review")
    pid = proposal["proposal_id"]
    with pytest.raises(ProposalStateError):
        service.approve_proposal(pid, owner=OWNER)
    with pytest.raises(ProposalStateError):
        service.approve_proposal(pid, owner=OWNER, note="short", acknowledge_weakening=True)
    approved = service.approve_proposal(pid, owner=OWNER, note="Rule reviewed with finance team",
                                        acknowledge_weakening=True)
    assert approved["status"] == "approved" and approved["decided_by"] == OWNER


def test_the_agent_cannot_approve_its_own_proposal(seeded, service):
    proposal = _evaluated(service, seeded, "evaluation_example")
    for who in ("system:feedback-analyzer", "agent", ""):
        with pytest.raises(ApprovalNotAllowedError):
            service.approve_proposal(proposal["proposal_id"], owner=who)
        with pytest.raises(ApprovalNotAllowedError):
            service.reject_proposal(proposal["proposal_id"], owner=who)
    assert service.get_proposal(proposal["proposal_id"])["status"] == "pending"


def test_a_proposal_can_only_be_decided_once(seeded, service):
    proposal = _evaluated(service, seeded, "evaluation_example")
    service.reject_proposal(proposal["proposal_id"], owner=OWNER, note="Not needed")
    with pytest.raises(ProposalStateError):
        service.approve_proposal(proposal["proposal_id"], owner=OWNER)
    with pytest.raises(ProposalStateError):
        service.reject_proposal(proposal["proposal_id"], owner=OWNER)


def test_approved_examples_are_exported_and_the_rules_do_not_change(seeded, service):
    from agents.prebill.context import add_related_invoices
    from agents.prebill.rules_engine import evaluate

    repo = seeded[0]
    invoice = three_invoices(seeded)[0]
    record = add_related_invoices(repo, repo.get_invoice(invoice))
    before = evaluate(record)
    proposal = _evaluated(service, seeded, "evaluation_example")
    service.approve_proposal(proposal["proposal_id"], owner=OWNER, note="Add to regression set")
    examples = service.approved_examples()
    assert len(examples) == 3 and all(e["rule_code"] == "price_mismatch" for e in examples)
    assert all(e["rule_should_flag"] is False for e in examples)  # owners said false positive
    assert evaluate(record) == before  # approval never edits the rules engine
    actions = [e["action"] for e in repo.list_audit(limit=50)]
    assert "learning_proposal_approved" in actions and "learning_proposal_created" in actions


def test_feedback_does_not_release_invoices_or_send_email(seeded, service):
    repo = seeded[0]
    invoice = three_invoices(seeded)[0]
    service.record_feedback(invoice_id=invoice, feedback_type="confirmed_discrepancy",
                            rule_code="price_mismatch", owner=OWNER)
    assert repo.is_invoice_released(invoice) is False


def test_bad_environment_values_fall_back_to_safe_defaults(seeded, monkeypatch):
    monkeypatch.setenv("LEARNING_MIN_EVIDENCE", "not-a-number")
    monkeypatch.setenv("LEARNING_FALSE_POSITIVE_RATIO", "5")
    svc = FeedbackLearningService(seeded[0])
    assert svc.min_evidence == 3 and svc.false_positive_ratio == 0.5


def test_database_errors_surface_instead_of_looking_successful(seeded, service, monkeypatch):
    def boom(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(service.repository, "connection", boom)
    with pytest.raises(sqlite3.OperationalError):
        service.list_feedback()
