"""Email providers with mocked HTTP only. Nothing here can send a real email."""

import httpx
import pytest

from app.services.email_provider import (
    EmailConfigurationError, EmailMessage, GraphEmailProvider, GraphSettings, SimulatedEmailProvider,
    get_email_provider, provider_status)

SETTINGS = GraphSettings("tenant-1", "client-1", "TOP-SECRET-VALUE", "ar@contoso.example", ("example.com",))
MSG = EmailMessage("buyer@example.com", "Reminder", "Body", "d-1")


def transport(calls, token_status=200, send_status=202, first_send_401=False):
    state = {"sent": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        if "oauth2/v2.0/token" in str(request.url):
            if token_status != 200:
                return httpx.Response(token_status, text="client_secret TOP-SECRET-VALUE invalid")
            return httpx.Response(200, json={"access_token": f"tok{len([c for c in calls if 'token' in c[1]])}", "expires_in": 3600})
        if request.url.path.endswith("/sendMail"):
            state["sent"] += 1
            if first_send_401 and state["sent"] == 1:
                return httpx.Response(401)
            return httpx.Response(send_status, headers={"request-id": "req-1"})
        if "mailFolders/inbox/messages" in request.url.path:
            return httpx.Response(200, json={"value": [{"id": "m1", "subject": "Re: INV", "from": {"emailAddress": {"address": "a@example.com"}},
                                                        "receivedDateTime": "2026-05-01T00:00:00Z", "bodyPreview": "paid"}]})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_default_provider_is_simulated_and_needs_no_credentials(monkeypatch):
    monkeypatch.delenv("EMAIL_PROVIDER", raising=False)
    provider = get_email_provider()
    result = provider.send(MSG)
    assert provider.name == "simulated" and result.ok and result.status == "delivered_simulated"
    assert provider_status() == {"provider": "simulated", "live_verified": False, "configured": True}


def test_graph_config_validation_names_missing_variables(monkeypatch):
    for name in ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "GRAPH_MAILBOX", "GRAPH_ALLOWED_RECIPIENT_DOMAINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EMAIL_PROVIDER", "graph")
    with pytest.raises(EmailConfigurationError, match="GRAPH_TENANT_ID"):
        get_email_provider()
    assert provider_status()["configured"] is False and "GRAPH_CLIENT_SECRET" in provider_status()["missing"]
    assert "TOP-SECRET" not in repr(SETTINGS)


def test_empty_graph_environment_is_not_replaced_by_process_environment(monkeypatch):
    monkeypatch.setenv("GRAPH_TENANT_ID", "ambient-tenant")

    settings = GraphSettings.from_env({})

    assert "GRAPH_TENANT_ID" in settings.missing()


def test_unknown_provider_rejected():
    with pytest.raises(EmailConfigurationError):
        get_email_provider("smtp")


def test_graph_send_is_mocked_and_reports_accepted_not_delivered():
    calls = []
    result = GraphEmailProvider(SETTINGS, transport(calls)).send(MSG)
    assert result.ok and result.status == "accepted_by_graph" and result.message_id == "req-1"
    assert all(url.startswith(("https://login.microsoftonline.com", "https://graph.microsoft.com")) for _, url in calls)


def test_recipient_outside_allowlist_is_refused_without_any_http_call():
    calls = []
    result = GraphEmailProvider(SETTINGS, transport(calls)).send(EmailMessage("someone@evil.test", "s", "b", "d"))
    assert not result.ok and result.error == "recipient_domain_not_allowed" and calls == []


def test_token_is_cached_and_refreshed_after_401():
    calls = []
    provider = GraphEmailProvider(SETTINGS, transport(calls, first_send_401=True))
    assert provider.send(MSG).ok
    assert len([c for c in calls if "token" in c[1]]) == 2   # initial + forced refresh after 401
    calls.clear()
    assert provider.send(MSG).ok
    assert [c for c in calls if "token" in c[1]] == []       # cached token reused


def test_auth_failure_is_reported_without_leaking_secrets():
    result = GraphEmailProvider(SETTINGS, transport([], token_status=401)).send(MSG)
    assert not result.ok and result.error == "token_rejected_http_401"
    assert "TOP-SECRET" not in repr(result)


def test_graph_error_status_is_a_failure():
    assert GraphEmailProvider(SETTINGS, transport([], send_status=403)).send(MSG).error == "graph_http_403"


def test_invalid_graph_timeout_is_reported_safely(monkeypatch):
    monkeypatch.setenv("EMAIL_PROVIDER", "graph")
    monkeypatch.setenv("GRAPH_TIMEOUT_SECONDS", "not-a-number")
    status = provider_status()
    assert status["configured"] is False
    assert status["missing"] == ["GRAPH_TIMEOUT_SECONDS"]
    assert "TOP-SECRET" not in repr(status)


@pytest.mark.parametrize("timeout", ["0", "-1", "nan", "inf"])
def test_nonpositive_or_nonfinite_graph_timeout_is_rejected(timeout):
    with pytest.raises(EmailConfigurationError, match="finite positive"):
        GraphSettings.from_env(
            {
                "GRAPH_TENANT_ID": "tenant-1",
                "GRAPH_CLIENT_ID": "client-1",
                "GRAPH_CLIENT_SECRET": "secret",
                "GRAPH_MAILBOX": "sender@example.com",
                "GRAPH_ALLOWED_RECIPIENT_DOMAINS": "example.com",
                "GRAPH_TIMEOUT_SECONDS": timeout,
            }
        )


def test_reply_retrieval_is_parsed():
    replies = GraphEmailProvider(SETTINGS, transport([])).fetch_replies()
    assert replies[0]["from"] == "a@example.com" and replies[0]["subject"] == "Re: INV"


def test_logs_do_not_contain_credentials(caplog):
    import logging
    with caplog.at_level(logging.DEBUG):
        GraphEmailProvider(SETTINGS, transport([], token_status=401)).send(MSG)
        GraphEmailProvider(SETTINGS, transport([])).send(MSG)
    assert "TOP-SECRET" not in caplog.text and "tok1" not in caplog.text


def test_exact_demo_address_can_be_allowed_without_opening_its_whole_domain():
    from dataclasses import replace
    only_address = replace(SETTINGS, allowed_domains=(), allowed_addresses=("demo.owner@gmail.com",))
    assert GraphSettings.from_env({"GRAPH_ALLOWED_RECIPIENT_ADDRESSES": " Demo.Owner@gmail.com , not-an-address"}).allowed_addresses == ("demo.owner@gmail.com",)
    calls = []
    ok = GraphEmailProvider(only_address, transport(calls)).send(EmailMessage("Demo.Owner@gmail.com", "s", "b", "d"))
    assert ok.ok and ok.status == "accepted_by_graph"
    calls2 = []
    other = GraphEmailProvider(only_address, transport(calls2)).send(EmailMessage("someone.else@gmail.com", "s", "b", "d"))
    assert not other.ok and other.error == "recipient_domain_not_allowed" and calls2 == []
    assert "GRAPH_ALLOWED_RECIPIENT_DOMAINS" not in only_address.missing()  # an address list alone is enough
