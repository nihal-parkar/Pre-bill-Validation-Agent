"""Backend API integration for login, dashboard, review, collections, replies, drafts, permissions, audit."""
import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

OWNER = "owner@example.test"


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


AGENT = {"X-API-Key": "agent"}


def owner(client):
    token = client.post("/api/v1/auth/login", json={"email": OWNER, "password": "pw"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _stage_passed_invoice(client):
    """Provide an isolated persisted pass result for release-endpoint tests."""
    repository = client.app.state.repository
    candidate = next(
        invoice
        for invoice in repository.list_invoices(limit=1000)
        if not repository.is_invoice_released(invoice["invoice_id"])
    )
    repository.save_prebill(
        candidate["invoice_id"],
        {
            "invoice_id": candidate["invoice_id"],
            "decision": "passed",
            "severity": "none",
            "variances": [],
        },
    )
    return candidate["invoice_id"]


def test_login_rejects_bad_credentials_and_issues_owner_token(client):
    assert client.post("/api/v1/auth/login", json={"email": OWNER, "password": "bad"}).status_code == 401
    assert client.get("/api/v1/me", headers=owner(client)).json()["kind"] == "user"
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer bgs1.x.y"}).status_code == 401
    assert client.get("/api/v1/dashboard/summary").status_code == 401


def test_dashboard_uses_live_data(client):
    data = client.get("/api/v1/dashboard/summary", headers=owner(client)).json()
    assert data["data_source"] == "live" and data["invoices"]["total"] == 410
    assert (
        data["invoices"]["passed"]
        + data["invoices"]["flagged"]
        + data["invoices"]["held"]
        + data["invoices"]["needs_review"]
        + data["invoices"]["released"]
        + data["invoices"]["pending"]
        == 410
    )
    assert data["receivables"]["overdue_invoices"] == 29 and data["ageing"]


def test_review_view_has_variances_and_evidence(client):
    review = client.get("/api/v1/prebill/invoices/INV-0145/review", headers=owner(client)).json()
    assert review["decision"] == "HOLD" and review["variances"] and review["line_comparison"] and review["evidence"]
    assert review["financials"]["working"] and review["release_allowed"] is False
    assert client.get("/api/v1/prebill/invoices/NOPE/review", headers=owner(client)).status_code == 404


def test_agent_can_never_approve_or_reject(client):
    assert client.post("/api/v1/invoices/INV-0001/approvals", headers=AGENT, json={"owner_email": OWNER}).status_code == 403
    assert client.post("/api/v1/invoices/INV-0001/reject", headers=AGENT, json={}).status_code == 403
    assert client.post("/api/v1/invoices/INV-0001/approvals", headers={"X-API-Key": "wrong"}, json={}).status_code == 401


def test_admin_api_key_cannot_impersonate_owner_or_send(caplog, client, monkeypatch):
    import app.api_extra

    def provider_must_not_be_requested():
        raise AssertionError("Unauthorized send request reached the email provider.")

    monkeypatch.setattr(
        app.api_extra.email_provider,
        "get_email_provider",
        provider_must_not_be_requested,
    )
    admin = {"X-API-Key": "admin"}

    assert (
        client.post(
            "/api/v1/invoices/INV-0001/approvals",
            headers=admin,
            json={"owner_email": OWNER},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/drafts/not-a-real-draft/send", headers=admin
        ).status_code
        == 403
    )
    assert "owner_action_denied" in caplog.text


def test_owner_release_requires_a_passed_invoice_and_is_audited(client):
    o = owner(client)
    assert client.post("/api/v1/invoices/INV-0145/approvals", headers=o, json={}).status_code == 409  # HOLD cannot be released
    invoice_id = _stage_passed_invoice(client)
    ok = client.post(f"/api/v1/invoices/{invoice_id}/approvals", headers=o, json={"note": "ok"})
    assert ok.status_code == 201
    audit = [e for e in client.get("/api/v1/audit?limit=500", headers=o).json()["items"] if e["action"] == "invoice_release_approved"]
    assert audit[0]["detail"]["previous_status"] == "passed" and audit[0]["detail"]["new_status"] == "released"
    assert audit[0]["detail"]["approval_reference"] == ok.json()["approval_id"]
    assert client.post(f"/api/v1/invoices/{invoice_id}/approvals", headers=o, json={}).status_code == 409  # not twice


def test_owner_can_reject_and_history_shows_it(client):
    o = owner(client)
    assert client.post("/api/v1/invoices/INV-0145/reject", headers=o, json={"note": "wrong price"}).status_code == 200
    assert client.get("/api/v1/prebill/invoices/INV-0145/review", headers=o).json()["status"] == "rejected"
    types = {i["type"] for i in client.get("/api/v1/approvals/history", headers=o).json()["items"]}
    assert "invoice_rejected" in types


def test_collections_overview_ageing_matches_ground_truth_totals(client):
    ov = client.get("/api/v1/collections/overview", headers=owner(client)).json()
    assert ov["as_of_date"] == "2026-05-10"
    assert sum(b["invoices"] for b in ov["ageing"]) == 35
    ranks = [a["priority_rank"] for a in ov["accounts"]]
    assert ranks == sorted(ranks) and ov["accounts"][0]["risk_score"] >= ov["accounts"][-1]["risk_score"]
    detail = client.get(f"/api/v1/collections/customers/{ov['accounts'][0]['customer_id']}", headers=owner(client)).json()
    assert detail["history"] is not None and detail["invoices"]


def test_sweep_creates_pending_drafts_once_and_agent_cannot_approve_them(client):
    o = owner(client)
    first = client.post("/api/v1/collections/sweep", headers=AGENT, json={}).json()
    assert first["drafts_created"] > 0
    assert client.post("/api/v1/collections/sweep", headers=AGENT, json={}).json()["drafts_created"] == 0
    drafts = client.get("/api/v1/drafts?status=pending", headers=o).json()["items"]
    assert len(drafts) == first["drafts_created"] and all("example.com" in d["to_email"] for d in drafts)
    did = drafts[0]["draft_id"]
    assert client.post(f"/api/v1/drafts/{did}/approve", headers=AGENT, json={}).status_code == 403
    assert client.post(f"/api/v1/drafts/{did}/simulate-send", headers=o).status_code == 409  # not approved yet
    assert client.post(f"/api/v1/drafts/{did}/approve", headers=o, json={}).json()["status"] == "approved"
    assert client.post(f"/api/v1/drafts/{did}/simulate-send", headers=o).json()["status"] == "sent"
    assert client.post(f"/api/v1/drafts/{did}/reject", headers=o, json={}).status_code == 409


def test_replies_are_classified_verified_and_processing_is_idempotent(client):
    o = owner(client)
    replies = client.get("/api/v1/replies", headers=o).json()["items"]
    assert {r["category"] for r in replies} == {"query", "already_paid", "promise_to_pay", "dispute"}
    assert all("true_category" not in r for r in replies)
    paid = next(r for r in replies if r["category"] == "already_paid")
    assert paid["payment_verified"] in (True, False) and paid["verification_note"]
    promise = next(r for r in replies if r["category"] == "promise_to_pay")
    first = client.post(f"/api/v1/replies/{promise['reply_id']}/process", headers=AGENT).json()
    assert first["state_changes"]
    assert client.post(f"/api/v1/replies/{promise['reply_id']}/process", headers=AGENT).json()["state_changes"] == []
    dispute = next(r for r in replies if r["category"] == "dispute")
    changes = client.post(f"/api/v1/replies/{dispute['reply_id']}/process", headers=AGENT).json()["state_changes"]
    assert any("Pre-Bill recheck" in c for c in changes)


def test_agent_can_save_only_pending_drafts_to_test_inbox(client):
    body = {"customer_id": "CUST-0001", "invoice_ids": ["INV-0001"], "subject": "Hi", "body": "Hello", "action": "reminder"}
    created = client.post("/api/v1/drafts", headers=AGENT, json=body)
    assert created.status_code == 201 and created.json()["status"] == "pending"
    assert created.json()["to_email"].endswith("@example.com")


def test_every_important_action_is_logged(client):
    o = owner(client)
    client.post("/api/v1/collections/sweep", headers=AGENT, json={})
    actions = {e["action"] for e in client.get("/api/v1/audit?limit=500", headers=o).json()["items"]}
    assert {"prebill_checked", "collection_draft_created", "owner_login"} <= actions


def test_second_sweep_does_not_duplicate_an_approved_but_unsent_draft(client):
    """Regression for the approved-not-yet-sent gap: approved drafts also block a repeat sweep."""
    o = owner(client)
    first = client.post("/api/v1/collections/sweep", headers=AGENT, json={}).json()
    assert first["drafts_created"] > 0
    drafts = client.get("/api/v1/drafts?status=pending", headers=o).json()["items"]
    for d in drafts:  # approve all, but do NOT send
        assert client.post(f"/api/v1/drafts/{d['draft_id']}/approve", headers=o, json={}).json()["status"] == "approved"
    again = client.post("/api/v1/collections/sweep", headers=AGENT, json={}).json()
    assert again["drafts_created"] == 0
    assert client.get("/api/v1/drafts?status=pending", headers=o).json()["items"] == []


def test_manual_duplicate_draft_is_rejected_with_409(client):
    o = owner(client)
    client.post("/api/v1/collections/sweep", headers=AGENT, json={})
    d = client.get("/api/v1/drafts?status=pending", headers=o).json()["items"][0]
    body = {"customer_id": d["customer_id"], "invoice_ids": d["invoice_ids"], "subject": "again", "body": "again",
            "action": d["action"], "tone": d["tone"], "review_reason": "dup test"}
    assert client.post("/api/v1/drafts", headers=AGENT, json=body).status_code == 409


def test_dispute_pauses_reminders_for_that_customer(client):
    o = owner(client)
    replies = client.get("/api/v1/replies", headers=o).json()["items"]
    dispute = next(r for r in replies if r["category"] == "dispute")
    client.post(f"/api/v1/replies/{dispute['reply_id']}/process", headers=AGENT)
    client.post("/api/v1/collections/sweep", headers=AGENT, json={})
    drafts = client.get("/api/v1/drafts?status=pending", headers=o).json()["items"]
    blocked = [d for d in drafts if d["customer_id"] == dispute["customer_id"] and dispute["invoice_id"] in d["invoice_ids"]
               and d.get("action") in ("reminder", "firm_reminder", "escalation")]
    assert blocked == []


def test_agent_cannot_send_or_approve_drafts_or_invoices(client):
    o = owner(client)
    client.post("/api/v1/collections/sweep", headers=AGENT, json={})
    did = client.get("/api/v1/drafts?status=pending", headers=o).json()["items"][0]["draft_id"]
    for path in (f"/api/v1/drafts/{did}/approve", f"/api/v1/drafts/{did}/reject", f"/api/v1/drafts/{did}/simulate-send",
                 "/api/v1/invoices/INV-0001/approvals", "/api/v1/invoices/INV-0001/reject"):
        assert client.post(path, headers=AGENT, json={}).status_code == 403, path
    assert client.get("/api/v1/drafts?status=pending", headers=o).json()["items"]  # still pending, nothing sent


def test_invalid_state_transitions_are_rejected(client):
    o = owner(client)
    client.post("/api/v1/collections/sweep", headers=AGENT, json={})
    did = client.get("/api/v1/drafts?status=pending", headers=o).json()["items"][0]["draft_id"]
    assert client.post(f"/api/v1/drafts/{did}/simulate-send", headers=o).status_code == 409   # send before approve
    client.post(f"/api/v1/drafts/{did}/approve", headers=o, json={})
    assert client.post(f"/api/v1/drafts/{did}/approve", headers=o, json={}).status_code == 409  # approve twice
    client.post(f"/api/v1/drafts/{did}/simulate-send", headers=o)
    assert client.post(f"/api/v1/drafts/{did}/simulate-send", headers=o).status_code == 409   # send twice
    invoice_id = _stage_passed_invoice(client)
    assert client.post(f"/api/v1/invoices/{invoice_id}/approvals", headers=o, json={}).status_code == 201
    assert client.post(f"/api/v1/invoices/{invoice_id}/reject", headers=o, json={}).status_code == 409  # released can't be rejected


def test_invalid_and_expired_sessions_are_rejected(client):
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/api/v1/dashboard/summary").status_code in (401, 403)
    assert client.post("/api/v1/invoices/INV-0001/approvals", json={}).status_code in (401, 403)


class _FailingProvider:
    name = "graph"

    def send(self, message):
        from app.services.email_provider import SendResult
        return SendResult("graph", "failed", False, error="graph_http_500")


def _approved_draft(client):
    o = owner(client)
    client.post("/api/v1/collections/sweep", headers=AGENT, json={})
    did = client.get("/api/v1/drafts?status=pending", headers=o).json()["items"][0]["draft_id"]
    return o, did


def test_send_endpoint_needs_owner_approval_and_agents_cannot_call_it(client):
    o, did = _approved_draft(client)
    assert client.post(f"/api/v1/drafts/{did}/send", headers=AGENT).status_code == 403
    assert client.post(f"/api/v1/drafts/{did}/send", headers=o).status_code == 409        # not approved yet
    client.post(f"/api/v1/drafts/{did}/approve", headers=o, json={})
    sent = client.post(f"/api/v1/drafts/{did}/send", headers=o)
    assert sent.status_code == 200 and sent.json()["status"] == "sent"                    # simulated default
    assert client.get("/api/v1/email/status", headers=o).json()["provider"] == "simulated"


def test_failed_provider_leaves_draft_approved_and_is_audited(client, monkeypatch):
    from app.services import email_provider
    o, did = _approved_draft(client)
    client.post(f"/api/v1/drafts/{did}/approve", headers=o, json={})
    monkeypatch.setattr(email_provider, "get_email_provider", lambda: _FailingProvider())
    assert client.post(f"/api/v1/drafts/{did}/send", headers=o).status_code == 502
    assert client.get(f"/api/v1/drafts/{did}", headers=o).json()["status"] == "approved"
    actions = {e["action"] for e in client.get("/api/v1/audit?limit=500", headers=o).json()["items"]}
    assert "draft_send_failed" in actions


def test_misconfigured_graph_returns_503_and_sends_nothing(client, monkeypatch):
    o, did = _approved_draft(client)
    client.post(f"/api/v1/drafts/{did}/approve", headers=o, json={})
    monkeypatch.setenv("EMAIL_PROVIDER", "graph")
    for name in ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "GRAPH_MAILBOX", "GRAPH_ALLOWED_RECIPIENT_DOMAINS"):
        monkeypatch.delenv(name, raising=False)
    assert client.post(f"/api/v1/drafts/{did}/send", headers=o).status_code == 503
    assert client.get(f"/api/v1/drafts/{did}", headers=o).json()["status"] == "approved"
