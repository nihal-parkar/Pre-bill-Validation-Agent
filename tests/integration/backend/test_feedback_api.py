"""Feedback / learning API: who may do what, error codes, and safety rules (local only)."""

import importlib
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

OWNER = "owner@example.test"
AGENT = {"X-API-Key": "agent"}
ADMIN = {"X-API-Key": "admin"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[3]
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlite")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("DATA_DIR", str(repo_root / "data_improved"))
    monkeypatch.setenv("BILLGUARD_AUTO_VALIDATE", "1")
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("AZURE_KEY_VAULT_URL", "")
    monkeypatch.setenv("BILLGUARD_API_KEY", "admin")
    monkeypatch.setenv("BILLGUARD_AGENT_API_KEY", "agent")
    monkeypatch.setenv("OWNER_PASSWORD", "pw")
    monkeypatch.setenv("BILLGUARD_SESSION_SECRET", "test-only-session-secret")
    monkeypatch.setenv("APPROVAL_OWNER_EMAIL", OWNER)
    import app.config
    importlib.reload(app.config)
    import app.main
    importlib.reload(app.main)
    with TestClient(app.main.create_app()) as c:
        yield c


def owner(client):
    token = client.post("/api/v1/auth/login", json={"email": OWNER, "password": "pw"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def flagged_invoices(client, code="price_mismatch", count=3):
    repo = client.app.state.repository
    found = []
    for item in repo.list_invoices(limit=100000):
        validation = repo.get_latest_validation(item["invoice_id"])
        if validation and code in {v["code"] for v in validation["result"]["variances"]}:
            found.append(item["invoice_id"])
        if len(found) == count:
            return found
    raise AssertionError("sample data has too few flagged invoices")


def body(invoice_id, feedback_type="false_positive", rule_code="price_mismatch", **extra):
    return {"invoice_id": invoice_id, "feedback_type": feedback_type, "rule_code": rule_code, **extra}


def test_feedback_requires_a_signed_in_human_owner(client):
    invoice = flagged_invoices(client)[0]
    assert client.post("/api/v1/feedback", json=body(invoice)).status_code == 401
    assert client.post("/api/v1/feedback", json=body(invoice), headers=AGENT).status_code == 403
    assert client.post("/api/v1/feedback", json=body(invoice), headers=ADMIN).status_code == 403  # no impersonation
    created = client.post("/api/v1/feedback", json=body(invoice), headers=owner(client))
    assert created.status_code == 201 and created.json()["owner"] == OWNER


def test_wrong_owner_email_is_refused(client):
    invoice = flagged_invoices(client)[0]
    response = client.post("/api/v1/feedback", json=body(invoice, owner_email="someone@else.test"),
                           headers=owner(client))
    assert response.status_code == 403


def test_duplicate_feedback_returns_409_and_listing_works_for_readers(client):
    invoice = flagged_invoices(client)[0]
    assert client.post("/api/v1/feedback", json=body(invoice), headers=owner(client)).status_code == 201
    assert client.post("/api/v1/feedback", json=body(invoice), headers=owner(client)).status_code == 409
    listed = client.get(f"/api/v1/feedback?invoice_id={invoice}", headers=AGENT).json()
    assert listed["count"] == 1
    assert client.get("/api/v1/feedback").status_code == 401


def test_bad_input_and_unknown_records_get_clear_errors(client):
    invoice = flagged_invoices(client)[0]
    headers = owner(client)
    assert client.post("/api/v1/feedback", json=body(invoice, rule_code="Bad Code!"), headers=headers).status_code == 422
    assert client.post("/api/v1/feedback", json=body(invoice, rule_code="made_up_rule"), headers=headers).status_code == 422
    assert client.post("/api/v1/feedback", json=body("INV-DOES-NOT-EXIST"), headers=headers).status_code == 404
    assert client.post("/api/v1/feedback", json=body(invoice, note="x" * 501), headers=headers).status_code == 422


def test_database_failure_returns_503_without_leaking_details(client, monkeypatch):
    invoice = flagged_invoices(client)[0]
    headers = owner(client)  # log in first: the login itself also uses the database

    def boom(*_a, **_k):
        raise sqlite3.OperationalError("unable to open database file C:\\secret\\path")
    monkeypatch.setattr(client.app.state.repository, "connection", boom)
    response = client.post("/api/v1/feedback", json=body(invoice), headers=headers)
    assert response.status_code == 503
    assert "secret" not in response.text and "sqlite" not in response.text.lower()


def _three_feedbacks(client):
    for invoice in flagged_invoices(client):
        assert client.post("/api/v1/feedback", json=body(invoice), headers=owner(client)).status_code == 201


def test_full_learning_loop_with_owner_approval(client):
    _three_feedbacks(client)
    # The agent may analyse and evaluate (pending proposals only) ...
    created = client.post("/api/v1/learning/proposals/generate", headers=AGENT).json()
    assert created["count"] == 2 and all(p["status"] == "pending" for p in created["created"])
    assert client.post("/api/v1/learning/proposals/generate", headers=AGENT).json()["count"] == 0
    example = next(p for p in created["created"] if p["kind"] == "evaluation_example")
    pid = example["proposal_id"]
    assert client.post(f"/api/v1/learning/proposals/{pid}/approve", json={}, headers=owner(client)).status_code == 409  # not evaluated yet
    assert client.post(f"/api/v1/learning/proposals/{pid}/evaluate", headers=AGENT).json()["evaluation_status"] == "passed"
    # ... but can never approve, and neither can the admin key.
    for headers in (AGENT, ADMIN):
        assert client.post(f"/api/v1/learning/proposals/{pid}/approve", json={}, headers=headers).status_code == 403
        assert client.post(f"/api/v1/learning/proposals/{pid}/reject", json={}, headers=headers).status_code == 403
    approved = client.post(f"/api/v1/learning/proposals/{pid}/approve", json={"note": "Looks right"},
                           headers=owner(client))
    assert approved.status_code == 200 and approved.json()["decided_by"] == OWNER
    assert client.post(f"/api/v1/learning/proposals/{pid}/approve", json={}, headers=owner(client)).status_code == 409
    examples = client.get("/api/v1/learning/approved-examples", headers=AGENT).json()
    assert examples["count"] == 3


def test_weakening_proposal_needs_explicit_acknowledgement(client):
    _three_feedbacks(client)
    review = next(p for p in client.post("/api/v1/learning/proposals/generate", headers=AGENT).json()["created"]
                  if p["kind"] == "rule_review")
    pid = review["proposal_id"]
    client.post(f"/api/v1/learning/proposals/{pid}/evaluate", headers=AGENT)
    assert client.post(f"/api/v1/learning/proposals/{pid}/approve", json={}, headers=owner(client)).status_code == 409
    ok = client.post(f"/api/v1/learning/proposals/{pid}/approve",
                     json={"acknowledge_weakening": True, "note": "Reviewed with the finance lead"},
                     headers=owner(client))
    assert ok.status_code == 200


def test_owner_can_reject_and_history_is_kept(client):
    _three_feedbacks(client)
    proposal = client.post("/api/v1/learning/proposals/generate", headers=AGENT).json()["created"][0]
    rejected = client.post(f"/api/v1/learning/proposals/{proposal['proposal_id']}/reject",
                           json={"note": "Not useful"}, headers=owner(client))
    assert rejected.json()["status"] == "rejected"
    assert client.get("/api/v1/feedback", headers=AGENT).json()["count"] == 3  # feedback history intact
    audit = [e["action"] for e in client.get("/api/v1/audit", headers=AGENT).json()["items"]]
    assert "learning_proposal_rejected" in audit and "validation_feedback_recorded" in audit


def test_learning_never_releases_invoices(client):
    repo = client.app.state.repository
    invoices = flagged_invoices(client)
    _three_feedbacks(client)
    for proposal in client.post("/api/v1/learning/proposals/generate", headers=AGENT).json()["created"]:
        client.post(f"/api/v1/learning/proposals/{proposal['proposal_id']}/evaluate", headers=AGENT)
    assert not any(repo.is_invoice_released(i) for i in invoices)
