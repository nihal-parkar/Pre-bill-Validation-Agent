"""The quality endpoint is behind login and never shows production figures from a test run."""

import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[3]
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "testing.json").write_text(json.dumps({"environment": "testing", "status": "measured", "tests": {"total": 3}}))
    (reports / "production.json").write_text(json.dumps({"environment": "production", "status": "measured", "coverage": {"line_percent": 99}}))
    for name, value in {
        "DATABASE_PROVIDER": "sqlite", "DATABASE_PATH": str(tmp_path / "q.db"), "DATA_DIR": str(repo_root / "data_improved"),
        "BILLGUARD_AUTO_VALIDATE": "0", "AUTH_MODE": "api_key", "AZURE_KEY_VAULT_URL": "", "BILLGUARD_API_KEY": "admin",
        "BILLGUARD_AGENT_API_KEY": "agent", "OWNER_PASSWORD": "pw", "BILLGUARD_SESSION_SECRET": "test-only-session-secret",
        "QUALITY_REPORT_DIR": str(reports),
    }.items():
        monkeypatch.setenv(name, value)
    import app.config
    importlib.reload(app.config)
    import app.main
    importlib.reload(app.main)
    with TestClient(app.main.create_app()) as c:
        yield c


def test_quality_requires_authentication(client):
    assert client.get("/api/v1/quality").status_code == 401


def test_measured_environment_is_shown_and_production_is_not(client):
    envs = {e["environment"]: e for e in client.get("/api/v1/quality", headers={"X-API-Key": "agent"}).json()["environments"]}
    assert envs["testing"]["status"] == "measured" and envs["testing"]["tests"]["total"] == 3
    assert envs["development"]["status"] == "unavailable"
    assert envs["production"]["status"] == "unavailable" and "coverage" not in envs["production"]
