from __future__ import annotations

import importlib
import logging
import time

import pytest
from fastapi.testclient import TestClient

OWNER_EMAIL = "owner@example.test"
OWNER_PASSWORD = "test-owner-password"
SESSION_SECRET = "test-session-secret-with-sufficient-entropy"


def build_login_app(tmp_path, monkeypatch, *, password=OWNER_PASSWORD, secret=SESSION_SECRET):
    database_path = tmp_path / "owner-login.db"
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlite")
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("APPROVAL_OWNER_EMAIL", OWNER_EMAIL)
    monkeypatch.setenv("OWNER_PASSWORD", password or "")
    monkeypatch.setenv("BILLGUARD_SESSION_SECRET", secret or "")
    monkeypatch.setenv("BILLGUARD_API_KEY", "test-admin-api-key")
    monkeypatch.setenv("BILLGUARD_AGENT_API_KEY", "test-agent-api-key")
    monkeypatch.setenv("AZURE_KEY_VAULT_URL", "")

    import app.config

    importlib.reload(app.config)
    import app.main

    main = importlib.reload(app.main)
    repository = main.Repository(database_path)
    application = main.create_app(
        repository=repository,
        api_key="test-admin-api-key",
        agent_api_key="test-agent-api-key",
        owner_password=password,
        session_secret=secret,
    )
    return application, repository


def test_owner_login_issues_verifiable_session_and_audits_login(tmp_path, monkeypatch):
    application, repository = build_login_app(tmp_path, monkeypatch)

    with TestClient(application) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["owner_email"] == OWNER_EMAIL
        assert body["expires_at"] > int(time.time())

        from app.auth.session import verify_token

        assert verify_token(body["token"], SESSION_SECRET) == OWNER_EMAIL
        assert client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {body['token']}"},
        ).json()["kind"] == "user"
        assert any(
            event["action"] == "owner_login"
            for event in repository.list_audit()
        )
        agent_release = client.post(
            "/api/invoices/INV-0001/approve-release",
            headers={"X-API-Key": "test-agent-api-key"},
            json={"owner_email": OWNER_EMAIL},
        )
        assert agent_release.status_code == 403


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("wrong@example.test", OWNER_PASSWORD),
        (OWNER_EMAIL, "incorrect-password"),
    ],
)
def test_invalid_owner_credentials_return_401_without_audit(
    tmp_path, monkeypatch, email, password
):
    application, repository = build_login_app(tmp_path, monkeypatch)

    with TestClient(application) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )

    assert response.status_code == 401
    assert not any(event["action"] == "owner_login" for event in repository.list_audit())


@pytest.mark.parametrize(
    ("password", "secret"),
    [(None, SESSION_SECRET), (OWNER_PASSWORD, None)],
)
def test_missing_owner_login_configuration_returns_503(
    tmp_path, monkeypatch, password, secret
):
    application, _ = build_login_app(
        tmp_path, monkeypatch, password=password, secret=secret
    )

    with TestClient(application) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD},
        )

    assert response.status_code == 503


def test_database_audit_failure_returns_503_without_issuing_token(
    tmp_path, monkeypatch
):
    from app.database.connection import DatabaseConnectionError

    application, repository = build_login_app(tmp_path, monkeypatch)

    def fail_audit(*args, **kwargs):
        raise DatabaseConnectionError(
            "SQL Server connection failed.",
            driver_error_type="OperationalError",
        )

    monkeypatch.setattr(repository, "record_audit", fail_audit)
    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD},
        )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_error"
    assert "token" not in response.json()


def test_unexpected_audit_failure_logs_type_but_not_error_details(
    tmp_path, monkeypatch, caplog
):
    application, repository = build_login_app(tmp_path, monkeypatch)

    def fail_audit(*args, **kwargs):
        raise RuntimeError("sensitive-test-marker")

    monkeypatch.setattr(repository, "record_audit", fail_audit)
    with TestClient(application, raise_server_exceptions=False) as client:
        with caplog.at_level(logging.ERROR, logger="billguard.api"):
            response = client.post(
                "/api/v1/auth/login",
                json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD},
            )

    assert response.status_code == 500
    assert "RuntimeError" in caplog.text
    assert "sensitive-test-marker" not in caplog.text
