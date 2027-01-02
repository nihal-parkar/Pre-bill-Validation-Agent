"""Shared HTTP client for the existing BillGuard API."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections import deque
from collections.abc import Awaitable
import os
from typing import Any, Literal, TypeVar
from urllib.parse import quote

import httpx
from sdk_compat import ToolError
from mcp.types import ToolAnnotations

logger = logging.getLogger("billguard.mcp")

DEFAULT_API_URL = "http://127.0.0.1:8000"
REQUEST_TIMEOUT_SECONDS = float(os.getenv("MCP_REQUEST_TIMEOUT_SECONDS", "60") or 60)
READ_RETRIES = 2                      # extra attempts for GET requests only (safe to repeat)
RETRY_STATUS = {502, 503, 504}
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,63}$")
PAGE_SIZE = 500
WRITE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)
READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    open_world_hint=False,
)

_T = TypeVar("_T")


class BackendAPIError(Exception):
    """A safe, user-facing failure while calling the BillGuard API."""


def clean_id(value: Any, name: str = "id") -> str:
    """Validate an identifier argument: short, plain characters only (no paths, quotes, spaces)."""
    if not isinstance(value, str) or not _ID.match(value):
        raise BackendAPIError(f"{name} must be 1-64 letters, digits, '.', '_', ':' or '-'.")
    return value


class BillGuardAPI:
    """HTTP access to existing API routes; this class does not access the database."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_API_URL,
        api_key: str | None = None,
        bearer_token: str | None = None,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("BILLGUARD_API_URL must use http:// or https://.")
        self.api_key = api_key
        self.bearer_token = bearer_token
        self.timeout = timeout
        self.transport = transport
        self.tool_metrics: deque = deque(maxlen=500)   # one entry per tool call: tool, ms, ok, correlation_id
        self.correlation_id = ""                       # set per tool call by call_tool()

    @classmethod
    def from_environment(cls) -> BillGuardAPI:
        """Read API connection settings without logging credential values."""
        return cls(
            base_url=os.getenv("BILLGUARD_API_URL") or os.getenv("BILLGUARD_API_BASE_URL", DEFAULT_API_URL),
            # Agents use the agent key (read + write, never approve). The admin key
            # BILLGUARD_API_KEY is deliberately NOT read here.
            api_key=os.getenv("BILLGUARD_AGENT_API_KEY"),
            bearer_token=None,
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        elif self.api_key:
            headers["X-API-Key"] = self.api_key
        else:
            raise BackendAPIError(
                "Set BILLGUARD_AGENT_API_KEY before calling tools."
            )
        return headers

    async def _request_json(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        attempts = 1 + (READ_RETRIES if method == "GET" else 0)   # never auto-retry writes
        headers = {"X-Correlation-ID": self.correlation_id} if self.correlation_id else None
        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            try:
                response = await client.request(method, path, params=params, json=json, headers=headers)
            except httpx.TimeoutException as error:
                self._log_http(method, "timeout", started, attempt)
                if attempt < attempts:
                    await asyncio.sleep(0.2 * attempt)
                    continue
                raise BackendAPIError("The BillGuard API request timed out.") from error
            except httpx.RequestError as error:
                self._log_http(method, "unreachable", started, attempt)
                if attempt < attempts:
                    await asyncio.sleep(0.2 * attempt)
                    continue
                raise BackendAPIError(
                    "Could not reach the BillGuard API. Check BILLGUARD_API_URL "
                    "and confirm the backend is running."
                ) from error
            self._log_http(method, response.status_code, started, attempt)
            if response.status_code in RETRY_STATUS and attempt < attempts:
                await asyncio.sleep(0.2 * attempt)
                continue
            break

        if not response.is_success:
            message = self._error_message(response)
            raise BackendAPIError(
                f"BillGuard API returned HTTP {response.status_code}: {message}"
            )

        try:
            payload = response.json()
        except ValueError as error:
            raise BackendAPIError("The BillGuard API returned invalid JSON.") from error
        if not isinstance(payload, dict):
            raise BackendAPIError("The BillGuard API returned an unexpected response.")
        return payload

    def _log_http(self, method: str, status: Any, started: float, attempt: int) -> None:
        # Method and status only: never URLs with ids in query strings, headers, keys or bodies.
        logger.info("mcp_backend_call method=%s status=%s ms=%.1f attempt=%d correlation_id=%s",
                    method, status, (time.monotonic() - started) * 1000, attempt, self.correlation_id or "-")

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        if response.status_code >= 500:
            return "The backend could not complete the request."
        try:
            payload = response.json()
        except ValueError:
            return "The request was rejected."
        if not isinstance(payload, dict):
            return "The request was rejected."

        error = payload.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        return "The request was rejected."

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers=self._headers(),
            timeout=self.timeout,
            transport=self.transport,
        )

    async def _get(self, path: str) -> dict[str, Any]:
        async with self._client() as client:
            return await self._request_json(client, "GET", path)

    async def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        return await self._get(f"/api/v1/invoices/{quote(clean_id(invoice_id, 'invoice_id'), safe='')}")

    async def get_purchase_order(self, po_number: str) -> dict[str, Any]:
        return await self._get(
            f"/api/v1/purchase-orders/{quote(clean_id(po_number, 'po_number'), safe='')}"
        )

    async def get_shipment(self, invoice_id: str) -> dict[str, Any]:
        invoice = await self.get_invoice(invoice_id)
        return {
            "invoice_id": invoice_id,
            "shipment": invoice.get("shipment"),
        }

    async def get_customer(self, customer_id: str) -> dict[str, Any]:
        return await self._get(f"/api/v1/customers/{quote(clean_id(customer_id, 'customer_id'), safe='')}")

    async def get_payment_history(self, invoice_id: str) -> dict[str, Any]:
        clean_id(invoice_id, "invoice_id")
        payments: list[dict[str, Any]] = []
        offset = 0
        async with self._client() as client:
            while True:
                page = await self._request_json(
                    client,
                    "GET",
                    "/api/v1/payments",
                    params={
                        "invoice_id": invoice_id,
                        "limit": PAGE_SIZE,
                        "offset": offset,
                    },
                )
                items = page.get("items")
                count = page.get("count")
                if (
                    not isinstance(items, list)
                    or not isinstance(count, int)
                    or count < 0
                    or count != len(items)
                    or any(not isinstance(item, dict) for item in items)
                ):
                    raise BackendAPIError(
                        "The BillGuard API returned an invalid payments page."
                    )
                payments.extend(items)
                if count < PAGE_SIZE:
                    break
                offset += count

        return {"invoice_id": invoice_id, "payments": payments, "count": len(payments)}

    async def validate_invoice(
        self, invoice_id: str, engine: Literal["rules", "llm"] = "rules"
    ) -> dict[str, Any]:
        if engine not in {"rules", "llm"}:
            raise BackendAPIError("engine must be 'rules' or 'llm'.")
        async with self._client() as client:
            return await self._request_json(
                client,
                "POST",
                f"/api/v1/invoices/{quote(clean_id(invoice_id, 'invoice_id'), safe='')}/validate",
                params={"engine": engine} if engine != "rules" else None,
            )

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """POST once (writes are never auto-retried). Repeat-safety comes from the backend, which is
        idempotent where it matters: a repeated sweep or duplicate draft creates nothing new, an
        already-processed reply changes nothing, and validation is a pure re-evaluation."""
        async with self._client() as client:
            return await self._request_json(client, "POST", path, json=body)

    # ---- read-only helpers (new backend routes) ----
    async def get_overdue_invoices(
        self, customer_id: str | None = None, bucket: str | None = None
    ) -> dict[str, Any]:
        if customer_id:
            clean_id(customer_id, "customer_id")
        if bucket and bucket not in {"current", "1-30", "31-60", "61-90", "90+"} and not _ID.match(bucket):
            raise BackendAPIError("bucket has an unexpected format.")
        params = {k: v for k, v in {"customer_id": customer_id, "bucket": bucket}.items() if v}
        async with self._client() as client:
            return await self._request_json(
                client, "GET", "/api/v1/collections/overdue-invoices", params=params or None
            )

    async def get_validation_results(self, invoice_id: str) -> dict[str, Any]:
        return await self._get(f"/api/v1/prebill/invoices/{quote(clean_id(invoice_id, 'invoice_id'), safe='')}/review")

    async def get_prediction_history(self, invoice_id: str) -> dict[str, Any]:
        return await self._get(f"/api/v1/learning/predictions?invoice_id={quote(clean_id(invoice_id, 'invoice_id'), safe='')}&limit=10")

    async def get_verified_cases(self, invoice_id: str) -> dict[str, Any]:
        return await self._get(f"/api/v1/learning/verified-cases?invoice_id={quote(clean_id(invoice_id, 'invoice_id'), safe='')}")

    async def get_collection_status(self, invoice_id: str) -> dict[str, Any]:
        return await self._get(f"/api/v1/collections/status/{quote(clean_id(invoice_id, 'invoice_id'), safe='')}")

    # ---- write helpers (drafts / review state only; never approve or send) ----
    async def save_collection_draft(self, body: dict[str, Any]) -> dict[str, Any]:
        return await self._post("/api/v1/drafts", body)

    async def run_collections_sweep(self, customer_ids: list[str] | None = None) -> dict[str, Any]:
        if customer_ids is not None:
            if not isinstance(customer_ids, list) or len(customer_ids) > 100:
                raise BackendAPIError("customer_ids must be a list of at most 100 ids.")
            for item in customer_ids:
                clean_id(item, "customer_ids item")
        return await self._post("/api/v1/collections/sweep", {"customer_ids": customer_ids})

    async def process_customer_reply(self, reply_id: str) -> dict[str, Any]:
        return await self._post(f"/api/v1/replies/{quote(clean_id(reply_id, 'reply_id'), safe='')}/process", {})


async def call_tool(operation: Awaitable[_T], api: "BillGuardAPI | None" = None) -> _T:
    """Run one tool operation: assign a correlation id, measure real latency (ms), log it, and convert
    backend failures into errors the MCP client can display. Latency is measured, not configured."""
    name = getattr(getattr(operation, "cr_code", None), "co_name", "tool")
    correlation_id = uuid.uuid4().hex[:12]
    if api is not None:
        api.correlation_id = correlation_id
    started = time.monotonic()
    ok = False
    try:
        result = await operation
        ok = True
        return result
    except BackendAPIError as error:
        raise ToolError(str(error)) from error
    finally:
        millis = round((time.monotonic() - started) * 1000, 2)
        if api is not None:
            api.tool_metrics.append({"tool": name, "latency_ms": millis, "ok": ok, "correlation_id": correlation_id})
        logger.info("mcp_tool tool=%s ok=%s latency_ms=%.2f correlation_id=%s", name, ok, millis, correlation_id)
