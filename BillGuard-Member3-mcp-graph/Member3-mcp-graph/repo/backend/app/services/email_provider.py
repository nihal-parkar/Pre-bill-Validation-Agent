"""Email providers: Simulated (default) and Microsoft Graph (optional).

Rules that hold for every provider:
  * ``send`` is only ever called by backend code AFTER the draft has been approved by the signed-in
    owner (CollectionsService.send_approved / simulate_send); agents and MCP have no path to it.
  * Credentials come from environment variables (or Key Vault via app.secrets), are never logged and
    never appear in results or errors.
  * The Graph provider is NOT verified against a real tenant in this repository. It is exercised
    with mocked HTTP only. Treat it as unproven until someone runs the manual test in
    docs/email_graph.md with real credentials and permissions.

EMAIL_PROVIDER=simulated (default) | graph
Graph settings: GRAPH_TENANT_ID, GRAPH_CLIENT_ID, GRAPH_CLIENT_SECRET, GRAPH_MAILBOX (sender),
GRAPH_ALLOWED_RECIPIENT_DOMAINS (comma list; required: refuses to send anywhere else),
optional GRAPH_AUTHORITY_HOST (default https://login.microsoftonline.com), GRAPH_TIMEOUT_SECONDS.
"""

from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote

import httpx

logger = logging.getLogger("billguard.email")
GRAPH_ROOT = "https://graph.microsoft.com/v1.0"


class EmailConfigurationError(RuntimeError):
    """The selected provider is not (fully) configured."""


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    body: str
    draft_id: str = ""


@dataclass(frozen=True)
class SendResult:
    provider: str
    status: str                 # delivered_simulated | accepted_by_graph | failed
    ok: bool
    message_id: str | None = None
    error: str | None = None    # safe code/message, never a secret
    at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


class EmailProvider(Protocol):
    name: str

    def send(self, message: EmailMessage) -> SendResult: ...

    def fetch_replies(self, since: datetime | None = None, limit: int = 25) -> list[dict[str, Any]]: ...


class SimulatedEmailProvider:
    """Default. Delivers nothing; records that the message would have gone to the test inbox."""

    name = "simulated"

    def send(self, message: EmailMessage) -> SendResult:
        return SendResult(self.name, "delivered_simulated", True, message_id=f"sim-{message.draft_id}"[:64])

    def fetch_replies(self, since=None, limit: int = 25) -> list[dict[str, Any]]:
        return []  # simulated replies come from data_improved/customer_replies.csv


@dataclass(frozen=True)
class GraphSettings:
    tenant_id: str = ""
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    mailbox: str = ""
    allowed_domains: tuple[str, ...] = ()
    authority_host: str = "https://login.microsoftonline.com"
    timeout_seconds: float = 20.0
    allowed_addresses: tuple[str, ...] = ()  # exact addresses, e.g. one demo inbox, without opening a whole domain

    @classmethod
    def from_env(cls, env=None) -> "GraphSettings":
        get = (os.environ if env is None else env).get
        domains = tuple(d.strip().lower().lstrip("@") for d in (get("GRAPH_ALLOWED_RECIPIENT_DOMAINS") or "").split(",") if d.strip())
        addresses = tuple(a.strip().lower() for a in (get("GRAPH_ALLOWED_RECIPIENT_ADDRESSES") or "").split(",") if "@" in a)
        try:
            timeout = float(get("GRAPH_TIMEOUT_SECONDS") or 20)
        except ValueError:
            raise EmailConfigurationError("GRAPH_TIMEOUT_SECONDS must be a number") from None
        if not math.isfinite(timeout) or timeout <= 0:
            raise EmailConfigurationError(
                "GRAPH_TIMEOUT_SECONDS must be a finite positive number."
            )
        return cls((get("GRAPH_TENANT_ID") or "").strip(), (get("GRAPH_CLIENT_ID") or "").strip(),
                   (get("GRAPH_CLIENT_SECRET") or "").strip(), (get("GRAPH_MAILBOX") or "").strip(), domains,
                   (get("GRAPH_AUTHORITY_HOST") or "https://login.microsoftonline.com").strip().rstrip("/"), timeout, addresses)

    def missing(self) -> list[str]:
        names = {"GRAPH_TENANT_ID": self.tenant_id, "GRAPH_CLIENT_ID": self.client_id, "GRAPH_CLIENT_SECRET": self.client_secret,
                 "GRAPH_MAILBOX": self.mailbox, "GRAPH_ALLOWED_RECIPIENT_DOMAINS": self.allowed_domains or self.allowed_addresses}
        return [name for name, value in names.items() if not value]


class GraphEmailProvider:
    """Microsoft Graph via Entra ID client-credentials (application permissions Mail.Send / Mail.Read)."""

    name = "graph"

    def __init__(self, settings: GraphSettings | None = None, transport: httpx.BaseTransport | None = None):
        self.settings = settings or GraphSettings.from_env()
        missing = self.settings.missing()
        if missing:
            raise EmailConfigurationError("Graph email is not configured; missing: " + ", ".join(missing))
        if not self.settings.authority_host.startswith("https://"):
            raise EmailConfigurationError("GRAPH_AUTHORITY_HOST must start with https://")
        if (
            not math.isfinite(self.settings.timeout_seconds)
            or self.settings.timeout_seconds <= 0
        ):
            raise EmailConfigurationError(
                "GRAPH_TIMEOUT_SECONDS must be a finite positive number."
            )
        self._transport = transport
        self._token: str | None = None
        self._expires_at = 0.0

    # -- auth ------------------------------------------------------------------
    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.settings.timeout_seconds, transport=self._transport)

    def _get_token(self, force: bool = False) -> str:
        if self._token and not force and time.time() < self._expires_at - 60:
            return self._token
        s = self.settings
        try:
            with self._client() as client:
                response = client.post(f"{s.authority_host}/{s.tenant_id}/oauth2/v2.0/token", data={
                    "grant_type": "client_credentials", "client_id": s.client_id, "client_secret": s.client_secret,
                    "scope": "https://graph.microsoft.com/.default"})
        except httpx.HTTPError:
            raise _GraphFailure("token_unreachable") from None
        if response.status_code != 200:
            raise _GraphFailure(f"token_rejected_http_{response.status_code}")  # body may echo details: not included
        try:
            payload = response.json()
            self._token = payload["access_token"]
            self._expires_at = time.time() + int(payload.get("expires_in", 3600))
        except (ValueError, KeyError, TypeError):
            raise _GraphFailure("token_unreadable") from None
        return self._token

    def _call(self, method: str, path: str, **kwargs) -> httpx.Response:
        """Authenticated Graph call; on 401 (expired/revoked token) refresh once and retry."""
        for attempt in (1, 2):
            token = self._get_token(force=attempt == 2)
            try:
                with self._client() as client:
                    response = client.request(method, GRAPH_ROOT + path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
            except httpx.HTTPError:
                raise _GraphFailure("graph_unreachable") from None
            if response.status_code != 401 or attempt == 2:
                return response
        raise _GraphFailure("graph_unauthorized")  # pragma: no cover

    # -- operations -------------------------------------------------------------
    def _allowed(self, address: str) -> bool:
        clean = address.strip().lower()
        domain = clean.rsplit("@", 1)[-1]
        return "@" in clean and (clean in self.settings.allowed_addresses or domain in self.settings.allowed_domains)

    def send(self, message: EmailMessage) -> SendResult:
        if not self._allowed(message.to):
            logger.warning("graph_send_refused reason=recipient_domain_not_allowed draft=%s", message.draft_id)
            return SendResult(self.name, "failed", False, error="recipient_domain_not_allowed")
        payload = {"message": {"subject": message.subject, "body": {"contentType": "Text", "content": message.body},
                               "toRecipients": [{"emailAddress": {"address": message.to}}]}, "saveToSentItems": True}
        started = time.monotonic()
        try:
            mailbox = quote(self.settings.mailbox, safe="")
            response = self._call("POST", f"/users/{mailbox}/sendMail", json=payload)
        except _GraphFailure as failure:
            logger.warning("graph_send_failed code=%s draft=%s", failure.code, message.draft_id)
            return SendResult(self.name, "failed", False, error=failure.code)
        logger.info("graph_send status=%s ms=%.0f draft=%s", response.status_code, (time.monotonic() - started) * 1000, message.draft_id)
        if response.status_code == 202:   # Graph accepts the message; it does not report final delivery
            return SendResult(self.name, "accepted_by_graph", True, message_id=response.headers.get("request-id"))
        return SendResult(self.name, "failed", False, error=f"graph_http_{response.status_code}")

    def fetch_replies(self, since: datetime | None = None, limit: int = 25) -> list[dict[str, Any]]:
        params = {"$top": str(max(1, min(limit, 50))), "$select": "id,subject,from,receivedDateTime,bodyPreview",
                  "$orderby": "receivedDateTime desc"}
        if since is not None:
            params["$filter"] = f"receivedDateTime ge {since.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        mailbox = quote(self.settings.mailbox, safe="")
        response = self._call("GET", f"/users/{mailbox}/mailFolders/inbox/messages", params=params)
        if response.status_code != 200:
            raise EmailConfigurationError(f"Graph inbox read failed (HTTP {response.status_code}); check Mail.Read permission")
        return [{"message_id": m.get("id"), "subject": m.get("subject", ""),
                 "from": ((m.get("from") or {}).get("emailAddress") or {}).get("address"),
                 "received_at": m.get("receivedDateTime"), "preview": m.get("bodyPreview", "")}
                for m in response.json().get("value", [])]


class _GraphFailure(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def get_email_provider(name: str | None = None) -> EmailProvider:
    """Simulated unless EMAIL_PROVIDER=graph. A misconfigured graph provider raises; it never falls back silently."""
    chosen = (name or os.environ.get("EMAIL_PROVIDER") or "simulated").strip().lower()
    if chosen == "simulated":
        return SimulatedEmailProvider()
    if chosen == "graph":
        return GraphEmailProvider()
    raise EmailConfigurationError("EMAIL_PROVIDER must be 'simulated' or 'graph'")


def provider_status() -> dict[str, Any]:
    """Safe status for the UI/health: never returns secrets, never claims the integration is verified."""
    chosen = (os.environ.get("EMAIL_PROVIDER") or "simulated").strip().lower()
    status: dict[str, Any] = {"provider": chosen, "live_verified": False}
    if chosen == "graph":
        try:
            settings = GraphSettings.from_env()
        except EmailConfigurationError:
            status["missing"] = ["GRAPH_TIMEOUT_SECONDS"]
            status["configured"] = False
        else:
            status["missing"] = settings.missing()
            status["configured"] = not status["missing"] and settings.authority_host.startswith("https://")
    else:
        status["configured"] = chosen == "simulated"
    return status
