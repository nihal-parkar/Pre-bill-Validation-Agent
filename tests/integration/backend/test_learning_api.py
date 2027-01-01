"""Continuous-learning API: owner-only verification, tenant scoping, datasets, model registry, safe errors."""

import importlib
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

AGENT = {"X-API-Key": "agent"}
ADMIN = {"X-API-Key": "admin"}
BASE = "/api/v1/learning"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LEARNING_DATASET_SALT", "api-test-salt-0123456789")
    monkeypatch.setenv("LEARNING_MIN_EVAL_SAMPLES", "3")
    monkeypatch.setenv("LEARNING_DATASET_DIR", str(tmp_path / "datasets"))  # never write into the repo
    from app.main import create_app
    from app.services.repository import Repository
    repo = Repository(tmp_path / "api.db")
    repo.seed_from_files(Path(__file__).resolve().parents[3] / "data_improved")
    app = create_app(repository=repo, api_key="admin", agent_api_key="agent", owner_password="pw", session_secret="test-only-session-secret")
    with TestClient(app) as c:
        c.repo = repo
        yield c


def validate(client, invoice_id):
    assert client.post(f"/api/v1/invoices/{invoice_id}/validate", headers=AGENT).status_code == 200


def owner(client):
    from app.config import APPROVAL_OWNER_EMAIL
    token = client.post("/api/v1/auth/login", json={"email": APPROVAL_OWNER_EMAIL, "password": "pw"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def prediction(client, invoice_id):
    if not client.get(f"{BASE}/predictions", params={"invoice_id": invoice_id}, headers=AGENT).json()["items"]:
        validate(client, invoice_id)
    return client.get(f"{BASE}/predictions", params={"invoice_id": invoice_id}, headers=AGENT).json()["items"][0]


def confirm(client, headers, invoice_id):
    p = prediction(client, invoice_id)
    body = {"invoice_id": invoice_id, "owner_decision": "agrees", "final_outcome": "discrepancy" if p["discrepancy_codes"] else "valid",
            "corrected_codes": p["discrepancy_codes"]}
    return client.post(f"{BASE}/invoice-feedback", json=body, headers=headers)


def test_every_validation_has_a_stored_prediction_readable_by_the_agent(client):
    item = prediction(client, "INV-0001")
    assert item["engine"] == "rules" and item["routing"]["llm_used"] is False and item["invoice_id"] == "INV-0001"
    assert client.get(f"{BASE}/predictions", params={"invoice_id": "INV-0001"}).status_code == 401


def test_only_the_signed_in_owner_can_verify_a_label(client):
    from app.config import APPROVAL_OWNER_EMAIL
    validate(client, "INV-0001")
    body = {"invoice_id": "INV-0001", "owner_decision": "agrees", "final_outcome": "valid"}
    assert client.post(f"{BASE}/invoice-feedback", json=body).status_code == 401
    assert client.post(f"{BASE}/invoice-feedback", json=body, headers=AGENT).status_code == 403
    assert client.post(f"{BASE}/invoice-feedback", json=body, headers=ADMIN).status_code == 403  # no impersonation
    clean = next(i["invoice_id"] for i in client.get("/api/v1/invoices", params={"limit": 500}, headers=AGENT).json()["items"]
                 if not prediction(client, i["invoice_id"])["discrepancy_codes"])
    created = confirm(client, owner(client), clean)
    assert created.status_code == 201 and created.json()["owner"] == APPROVAL_OWNER_EMAIL and created.json()["verification_status"] == "owner_verified"
    assert confirm(client, owner(client), clean).status_code == 409  # duplicate


def test_bad_feedback_gets_clear_errors(client):
    headers = owner(client)
    flagged = next(i["invoice_id"] for i in client.get("/api/v1/invoices", params={"limit": 100}, headers=AGENT).json()["items"]
                   if prediction(client, i["invoice_id"])["discrepancy_codes"])
    wrong = {"invoice_id": flagged, "owner_decision": "agrees", "final_outcome": "valid"}
    assert client.post(f"{BASE}/invoice-feedback", json=wrong, headers=headers).status_code == 422
    short = {**wrong, "owner_decision": "disagrees", "explanation": "no"}
    assert client.post(f"{BASE}/invoice-feedback", json=short, headers=headers).status_code == 422
    assert client.post(f"{BASE}/invoice-feedback", json={**wrong, "invoice_id": "INV-NOPE"}, headers=headers).status_code == 404
    assert client.post(f"{BASE}/invoice-feedback", json={**wrong, "owner_decision": "maybe"}, headers=headers).status_code == 422
    assert client.post(f"{BASE}/invoice-feedback", json={**wrong, "explanation": "x" * 501}, headers=headers).status_code == 422


def test_verified_cases_are_scoped_to_the_invoices_own_customer(client):
    headers = owner(client)
    items = client.get("/api/v1/invoices", params={"limit": 500}, headers=AGENT).json()["items"]
    by_customer = {}
    for item in items:
        by_customer.setdefault(item["customer_id"], []).append(item["invoice_id"])
    (cust_a, inv_a), (cust_b, inv_b) = sorted(by_customer.items(), key=lambda kv: -len(kv[1]))[:2]
    for invoice_id in inv_a[:-1] + inv_b:
        assert confirm(client, headers, invoice_id).status_code == 201
    cases = client.get(f"{BASE}/verified-cases", params={"invoice_id": inv_a[-1]}, headers=AGENT).json()
    assert cases["scope"].startswith("same customer")
    with client.repo.connection() as conn:
        mine = {r["invoice_feedback_id"] for r in conn.execute("SELECT invoice_feedback_id FROM invoice_feedback WHERE customer_id=?", (cust_a,)).fetchall()}
    assert {c["case_ref"] for c in cases["items"]} <= mine
    assert client.get(f"{BASE}/verified-cases", params={"invoice_id": "INV-NOPE"}, headers=AGENT).status_code == 404


def label_many(client, count=140):
    headers = owner(client)
    for item in client.get("/api/v1/invoices", params={"limit": count}, headers=AGENT).json()["items"]:
        r = confirm(client, headers, item["invoice_id"]); assert r.status_code == 201, (item["invoice_id"], r.text)


def test_datasets_models_promotion_and_rollback_need_a_human_owner(client):
    label_many(client)
    for headers in (AGENT, ADMIN):
        assert client.post(f"{BASE}/datasets", json={}, headers=headers).status_code == 403
    headers = owner(client)
    built = client.post(f"{BASE}/datasets", json={"seed": 7}, headers=headers)
    assert built.status_code == 201, built.text
    assert built.json()["label_provenance"] == "owner_verified"
    dataset_id = built.json()["dataset_id"]
    assert client.get(f"{BASE}/datasets", headers=AGENT).json()["count"] == 1
    name = prediction(client, "INV-0001")["model_name"]
    assert client.post(f"{BASE}/models", json={"name": name, "kind": "rules"}, headers=AGENT).status_code == 403
    mid = client.post(f"{BASE}/models", json={"name": name, "kind": "rules"}, headers=headers).json()["model_version_id"]
    assert client.post(f"{BASE}/models/{mid}/promote", json={"dataset_id": dataset_id}, headers=headers).status_code == 409  # not evaluated yet
    evaluated = client.post(f"{BASE}/models/{mid}/evaluate", json={"dataset_id": dataset_id}, headers=AGENT)  # local calculation: agent may run it
    assert evaluated.status_code == 200 and evaluated.json()["metrics"]["false_acceptance_rate"] == 0.0
    for denied in (AGENT, ADMIN):
        assert client.post(f"{BASE}/models/{mid}/promote", json={"dataset_id": dataset_id}, headers=denied).status_code == 403
        assert client.post(f"{BASE}/models/rollback", json={}, headers=denied).status_code == 403
    promoted = client.post(f"{BASE}/models/{mid}/promote", json={"dataset_id": dataset_id, "note": "ok"}, headers=headers)
    assert promoted.status_code == 200 and promoted.json()["status"] == "active"
    assert client.post(f"{BASE}/models/rollback", json={}, headers=headers).status_code == 409  # nothing earlier to restore
    assert client.get(f"{BASE}/models", headers=AGENT).json()["count"] == 1


def test_metrics_usage_and_fine_tuning_status_are_readable_and_honest(client):
    label_many(client, count=40)
    metrics = client.get(f"{BASE}/metrics", headers=AGENT).json()
    assert metrics["label_source"] == "owner_verified" and metrics["models"]
    model = next(iter(metrics["models"].values()))
    assert model["false_acceptance_rate"] == 0.0 and model["sample_size"] == 40  # owner confirmed every rules prediction
    usage = client.get(f"{BASE}/token-usage", headers=AGENT).json()
    assert usage["kind"] == "estimated" and usage["predictions_without_any_llm_call"] == usage["predictions"] and usage["by_deployment"] == []
    nano = client.get(f"{BASE}/fine-tuning-status", params={"base_model": "gpt-4.1-nano"}, headers=AGENT).json()
    assert nano["supported"] is None and nano["verified_by_human"] is False
    assert client.get(f"{BASE}/fine-tuning-status", params={"base_model": "gpt-4.1-nano"}).status_code == 401


def test_learning_never_releases_invoices_and_db_errors_do_not_leak(client, monkeypatch):
    repo = client.repo
    headers = owner(client)
    assert confirm(client, headers, "INV-0001").status_code == 201
    assert repo.is_invoice_released("INV-0001") is False

    def boom(*_a, **_k):
        raise sqlite3.OperationalError("unable to open database file C:\\secret\\path")
    monkeypatch.setattr(repo, "connection", boom)
    response = client.get(f"{BASE}/token-usage", headers=AGENT)
    assert response.status_code == 503 and "secret" not in response.text and "sqlite" not in response.text.lower()


def test_rule_suggestions_are_suggest_only_and_need_recurring_evidence(client, monkeypatch):
    monkeypatch.setenv("LEARNING_MIN_EVIDENCE", "2")
    headers = owner(client)
    flagged = [i["invoice_id"] for i in client.get("/api/v1/invoices", params={"limit": 100}, headers=AGENT).json()["items"]
               if prediction(client, i["invoice_id"])["discrepancy_codes"]][:3]
    for invoice_id in flagged:  # the owner says every flagged invoice was actually fine
        body = {"invoice_id": invoice_id, "owner_decision": "disagrees", "final_outcome": "valid", "explanation": "Customer agreed this in writing."}
        assert client.post(f"{BASE}/invoice-feedback", json=body, headers=headers).status_code == 201
    result = client.get(f"{BASE}/rule-suggestions", headers=AGENT).json()
    assert result["applied_automatically"] is False and result["suggestions"]
    assert all(s["status"] == "suggestion_only" and s["kind"] == "review_false_alarms" for s in result["suggestions"])
    assert client.get(f"{BASE}/rule-suggestions").status_code == 401
