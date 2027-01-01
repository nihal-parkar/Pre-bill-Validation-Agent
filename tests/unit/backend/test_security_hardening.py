"""Security: key vault (fake client), production checks, CORS, error responses, headers, metrics, secrets in logs."""

import logging

import pytest
from fastapi.testclient import TestClient

from app.keyvault import KeyVaultError, load_key_vault_secrets
from app.observability import new_correlation_id
from app.security_checks import InsecureConfiguration, validate_production_settings


class FakeVault:
    def __init__(self, secrets):
        self.secrets = secrets

    def get_secret(self, name):
        if name not in self.secrets:
            raise KeyError(name)
        return type("S", (), {"value": self.secrets[name]})()


def test_key_vault_not_configured_is_a_noop():
    assert load_key_vault_secrets(environ={}) == []


def test_key_vault_fills_only_unset_variables():
    env = {"BILLGUARD_API_KEY": "from-env"}
    vault = FakeVault({"BILLGUARD-API-KEY": "from-vault", "OWNER-PASSWORD": "vault-pw"})
    loaded = load_key_vault_secrets(vault, environ=env)
    assert loaded == ["OWNER_PASSWORD"] and env["BILLGUARD_API_KEY"] == "from-env" and env["OWNER_PASSWORD"] == "vault-pw"


def test_key_vault_rejects_non_https_url():
    with pytest.raises(KeyVaultError):
        load_key_vault_secrets(environ={"AZURE_KEY_VAULT_URL": "http://v.vault.azure.net"})


def test_key_vault_logs_no_values(caplog):
    with caplog.at_level(logging.DEBUG):
        load_key_vault_secrets(FakeVault({"OWNER-PASSWORD": "TOP-SECRET-PW"}), environ={})
    assert "TOP-SECRET-PW" not in caplog.text


GOOD = {"BILLGUARD_ENV": "production", "BILLGUARD_API_KEY": "k" * 40, "BILLGUARD_AGENT_API_KEY": "a" * 40,
        "OWNER_PASSWORD": "Zx9!long-owner-pass", "BILLGUARD_SESSION_SECRET": "s" * 40}


def test_production_requires_real_secrets():
    validate_production_settings(GOOD)
    validate_production_settings({})  # development is unrestricted
    for name in ("BILLGUARD_API_KEY", "OWNER_PASSWORD", "BILLGUARD_SESSION_SECRET"):
        bad = {k: v for k, v in GOOD.items() if k != name}
        with pytest.raises(InsecureConfiguration, match=name):
            validate_production_settings(bad)
    with pytest.raises(InsecureConfiguration, match="placeholder"):
        validate_production_settings({**GOOD, "OWNER_PASSWORD": "change-me-owner-password"})
    with pytest.raises(InsecureConfiguration, match="differ"):
        validate_production_settings({**GOOD, "BILLGUARD_AGENT_API_KEY": GOOD["BILLGUARD_API_KEY"]})
    with pytest.raises(InsecureConfiguration, match="CORS"):
        validate_production_settings({**GOOD, "CORS_ALLOWED_ORIGINS": "*"})


def test_missing_secret_message_never_contains_values():
    try:
        validate_production_settings({**GOOD, "OWNER_PASSWORD": "change-me-super-secret"})
    except InsecureConfiguration as error:
        assert "super-secret" not in str(error)


def test_correlation_id_accepts_valid_and_replaces_garbage():
    assert new_correlation_id("INV-0001:trace-123") == "INV-0001:trace-123"
    assert len(new_correlation_id("bad id with spaces <script>")) == 16


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "s.db"))
    monkeypatch.setenv("BILLGUARD_API_KEY", "admin")
    monkeypatch.setenv("BILLGUARD_AGENT_API_KEY", "agent")
    monkeypatch.setenv("OWNER_PASSWORD", "pw")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://app.example.test")
    import app.config
    importlib.reload(app.config)
    import app.main
    importlib.reload(app.main)
    with TestClient(app.main.create_app()) as c:
        yield c


def test_headers_correlation_cors_and_metrics(client):
    r = client.get("/api/v1/health", headers={"X-Correlation-ID": "INV-0001-trace-1", "Origin": "https://app.example.test"})
    assert r.headers["X-Correlation-ID"] == "INV-0001-trace-1" and r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Access-Control-Allow-Origin"] == "https://app.example.test"
    other = client.get("/api/v1/health", headers={"Origin": "https://evil.test"})
    assert "Access-Control-Allow-Origin" not in other.headers
    metrics = client.get("/api/v1/metrics", headers={"X-API-Key": "agent"}).json()
    assert metrics["routes"]["GET /api/v1/health"]["count"] >= 2 and metrics["routes"]["GET /api/v1/health"]["avg_ms"] >= 0
    assert client.get("/api/v1/metrics").status_code in (401, 403)


def test_readiness_checks_database(client):
    assert client.get("/api/v1/health/ready").json()["database"] == "ok"


def test_unexpected_errors_are_generic_and_counted(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret-connection-string password=hunter2")
    monkeypatch.setattr(client.app.state.repository, "list_customers", boom)
    r = TestClient(client.app, raise_server_exceptions=False).get("/api/v1/customers", headers={"X-API-Key": "agent"})
    assert r.status_code == 500 and "hunter2" not in r.text and r.json()["error"]["code"] == "internal_error"
    assert r.json()["error"]["correlation_id"]


def test_database_errors_become_503(client, monkeypatch):
    import sqlite3

    def boom(*a, **k):
        raise sqlite3.OperationalError("database is locked: C:\\secret\\path.db")
    monkeypatch.setattr(client.app.state.repository, "list_customers", boom)
    r = TestClient(client.app, raise_server_exceptions=False).get("/api/v1/customers", headers={"X-API-Key": "agent"})
    assert r.status_code == 503 and "secret" not in r.text and r.json()["error"]["code"] == "database_error"


def test_wildcard_cors_refused():
    from fastapi import FastAPI
    from app.observability import ApiMetrics, install
    with pytest.raises(ValueError):
        install(FastAPI(), ApiMetrics(), ["*"])


def test_expired_and_tampered_session_tokens_rejected():
    from app.auth import session
    token, _ = session.issue_token("o@example.test", "secret", -5)
    assert session.verify_token(token, "secret") is None
    good, _ = session.issue_token("o@example.test", "secret", 60)
    assert session.verify_token(good, "secret") == "o@example.test"
    assert session.verify_token(good, "other-secret") is None
    assert session.verify_token(good[:-3] + "AAA", "secret") is None


def test_production_rejects_your_placeholder_values():
    """Values copied from .env.example (YOUR_...) must not be accepted in production."""
    from app import security_checks

    env = {
        "BILLGUARD_ENV": "production", "AUTH_MODE": "api_key",
        "BILLGUARD_API_KEY": "YOUR_ADMIN_KEY", "BILLGUARD_AGENT_API_KEY": "a-real-looking-agent-key-1",
        "OWNER_PASSWORD": "a-real-looking-password-1", "BILLGUARD_SESSION_SECRET": "x" * 40,
    }
    try:
        security_checks.validate_production_settings(env)
    except security_checks.InsecureConfiguration as error:
        assert "BILLGUARD_API_KEY still has a placeholder value" in str(error)
        assert "YOUR_ADMIN_KEY" not in str(error)  # names only, never the value
    else:
        raise AssertionError("placeholder value was accepted in production")
