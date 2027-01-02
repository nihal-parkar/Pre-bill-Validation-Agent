"""Deterministic Pre-Bill rules engine against seeded synthetic data (labels from ground truth)."""
from pathlib import Path

import pytest

from agents.prebill.context import add_related_invoices
from agents.prebill.rules_engine import evaluate
from app.services.repository import Repository

DATA = Path(__file__).resolve().parents[3] / "data_improved"


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    r = Repository(tmp_path_factory.mktemp("db") / "t.db")
    r.seed_from_files(DATA)
    return r


def run(repo, invoice_id):
    return evaluate(add_related_invoices(repo, repo.get_invoice(invoice_id)))


def codes(result):
    return {v["code"] for v in result["variances"]}


def test_clean_invoice_passes_with_evidence(repo):
    result = run(repo, "INV-0001")
    assert result["decision"] == "passed" and result["variances"] == []
    assert result["evidence"] and result["independently_verified"]


@pytest.mark.parametrize("invoice_id,code,decision", [
    ("INV-0145", "price_mismatch", "held"),           # price defect also over-billed qty in ground truth
    ("INV-0132", "freight_when_included", "flagged"),
    ("INV-0300", "missing_acceptance", "held"),
    ("INV-0401", "duplicate_invoice", "held"),
    ("INV-0387", "wrong_payment_terms", "flagged"),
])
def test_ground_truth_defects_are_detected(repo, invoice_id, code, decision):
    result = run(repo, invoice_id)
    assert code in codes(result)
    assert result["decision"] in (decision, "held")


def test_price_variance_amount_is_exact(repo):
    result = run(repo, "INV-0145")
    price = next(v for v in result["variances"] if v["code"] == "price_mismatch")
    assert price["expected"] == "9600.00" and price["actual"] == "10560.00"
    assert price["evidence"]


def test_missing_po_goes_to_human_review(repo):
    record = repo.get_invoice("INV-0001")
    record["po"] = None
    result = evaluate(record)
    assert result["decision"] == "needs_review" and result["confidence"] < 0.8


def test_missing_shipment_is_a_hold(repo):
    record = repo.get_invoice("INV-0001")
    record["shipment"] = None
    assert "missing_shipment" in codes(evaluate(record)) and evaluate(record)["decision"] == "held"


def test_original_of_a_duplicate_is_not_flagged_as_duplicate(repo):
    assert "duplicate_invoice" not in codes(run(repo, "INV-0095"))
