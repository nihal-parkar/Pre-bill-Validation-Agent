"""Microsoft Graph failure paths with mocked HTTP only. Nothing here can send a real email."""

import httpx
import pytest

from app.services.email_provider import (
    EmailConfigurationError, EmailMessage, GraphEmailProvider, GraphSettings, get_email_provider,
)

SECRET = "TOP-SECRET-VALUE"
SETTINGS = GraphSettings("tenant-1", "client-1", SECRET, "ar@contoso.example", ("example.com",))
MSG = EmailMessage("buyer@example.com", "Reminder", "Body", "d-1")


def provider(handler):
    return GraphEmailProvider(SETTINGS, httpx.MockTransport(handler))


def token_ok(request):
    return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})


def test_token_endpoint_timeout_is_a_failure_without_secrets():
    def handler(request):
        raise httpx.ConnectTimeout("timed out", request=request)
    result = provider(handler).send(MSG)
    assert not result.ok and result.error == "token_unreachable"
    assert SECRET not in repr(result)


def test_graph_unreachable_after_token_is_a_failure():
    def handler(request):
        if "oauth2" in str(request.url):
            return token_ok(request)
        raise httpx.ConnectError("no route", request=request)
    result = provider(handler).send(MSG)
    assert not result.ok and result.error == "graph_unreachable"


def test_malformed_token_response_is_reported_as_unreadable():
    for body in ("not json", '{"no_token": true}', "[]"):
        result = provider(lambda r, b=body: httpx.Response(200, text=b)).send(MSG)
        assert not result.ok and result.error == "token_unreadable", body


@pytest.mark.parametrize("status", [400, 403, 429, 500, 503])
def test_graph_rejections_and_throttling_never_look_successful(status):
    def handler(request):
        return token_ok(request) if "oauth2" in str(request.url) else httpx.Response(status)
    result = provider(handler).send(MSG)
    assert result.ok is False and result.error == f"graph_http_{status}"


def test_second_401_after_refresh_is_a_failure_not_a_loop():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        return token_ok(request) if "oauth2" in str(request.url) else httpx.Response(401)
    result = provider(handler).send(MSG)
    assert not result.ok and result.error == "graph_http_401"
    assert sum("sendMail" in c for c in calls) == 2  # exactly one retry


def test_reading_replies_fails_loudly_when_permission_is_missing():
    def handler(request):
        return token_ok(request) if "oauth2" in str(request.url) else httpx.Response(403)
    with pytest.raises(EmailConfigurationError, match="Mail.Read"):
        provider(handler).fetch_replies()


def test_disallowed_recipient_makes_no_network_call():
    def handler(request):
        raise AssertionError("no HTTP call is allowed for a refused recipient")
    refused = provider(handler).send(EmailMessage("someone@other.test", "S", "B", "d-2"))
    assert refused.error == "recipient_domain_not_allowed" and not refused.ok


def test_default_is_simulated_and_a_broken_graph_setup_never_falls_back(monkeypatch):
    for name in ("EMAIL_PROVIDER", "GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    assert get_email_provider().name == "simulated"
    with pytest.raises(EmailConfigurationError, match="missing"):
        get_email_provider("graph")
