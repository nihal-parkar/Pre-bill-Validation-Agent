"""The Azure check must refuse SQLite, never print secrets, and not call the network when config is incomplete."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import azure_e2e_check as check  # noqa: E402


def test_sqlite_is_refused(monkeypatch):
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlite")
    assert check.check_config()[0] == "FAIL"


def test_missing_settings_are_named_without_values(monkeypatch):
    for name in check.FOUNDRY_VARS:
        monkeypatch.delenv(name, raising=False)
    status, message = check.check_foundry_config()
    assert status == "FAIL" and "AZURE_AI_FOUNDRY_KEY" in message


def test_graph_refuses_to_send_outside_the_allowlist(monkeypatch):
    for name, value in {"GRAPH_TENANT_ID": "t", "GRAPH_CLIENT_ID": "c", "GRAPH_CLIENT_SECRET": "s-secret-value",
                        "GRAPH_MAILBOX": "ar@example.test", "GRAPH_ALLOWED_RECIPIENT_DOMAINS": "example.test"}.items():
        monkeypatch.setenv(name, value)
    import httpx

    class Resp:
        def __init__(self, code, data=None):
            self.status_code, self._d = code, data or {}

        def json(self):
            return self._d

    posted = []
    monkeypatch.setattr(httpx, "post", lambda url, **k: (posted.append(url), Resp(200, {"access_token": "tok"}))[1])
    monkeypatch.setattr(httpx, "get", lambda url, **k: Resp(200))
    status, message = check.check_graph("someone@other.test")
    assert status == "FAIL" and "allow" in message.lower()
    assert not any("sendMail" in u for u in posted)  # nothing was sent
    assert "s-secret-value" not in message


def test_a_crash_is_reported_by_type_only(monkeypatch):
    def boom():
        raise RuntimeError("server=secret-host.database.windows.net password=hunter2")
    status, message = check.run(boom)
    assert status == "FAIL" and "hunter2" not in message and "secret-host" not in message
