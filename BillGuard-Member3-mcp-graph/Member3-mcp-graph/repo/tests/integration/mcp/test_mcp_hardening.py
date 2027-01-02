"""MCP guardrails: malicious arguments, forbidden capabilities, permissions, latency, idempotency."""

from __future__ import annotations

import unittest

import httpx
from sdk_compat import Client

from backend_client import BackendAPIError, BillGuardAPI
from server import create_server
import auth


def make(handler, **kw):
    api = BillGuardAPI(base_url="http://bg.test", api_key="k", transport=httpx.MockTransport(handler))
    return api, create_server(api)


class McpHardeningTests(unittest.IsolatedAsyncioTestCase):
    async def test_malicious_ids_are_rejected_before_any_http_call(self):
        calls = []
        api, server = make(lambda r: calls.append(r) or httpx.Response(200, json={}))
        bad = ["../../admin", "INV-1/approve", "a b", "x" * 200, "INV-1?x=1", "", "INV-1;DROP TABLE"]
        async with Client(server) as client:
            for value in bad:
                try:
                    result = await client.call_tool("get_invoice", {"invoice_id": value})
                except Exception:  # some client versions raise on tool errors
                    continue
                self.assertTrue(result.is_error, value)
        self.assertEqual(calls, [])

    async def test_no_tool_can_approve_reject_release_or_send(self):
        _, server = make(lambda r: httpx.Response(200, json={}))
        async with Client(server) as client:
            names = {t.name for t in (await client.list_tools()).tools}
        self.assertEqual(len(names), 14)
        for name in names:
            for word in auth.FORBIDDEN_TOOL_WORDS:
                self.assertNotIn(word, name)
        for attempt in ("approve_invoice", "send_customer_email", "release_invoice", "reject_invoice"):
            with self.assertRaises(auth.PermissionDenied):
                auth.assert_tool_name_allowed(attempt)

    async def test_tool_cannot_reach_approval_or_send_endpoints(self):
        paths = []

        def handler(request):
            paths.append((request.method, request.url.path))
            return httpx.Response(200, json={"ok": True})

        _, server = make(handler)
        async with Client(server) as client:
            await client.call_tool("validate_invoice", {"invoice_id": "INV-1"})
            await client.call_tool("run_collections_sweep", {})
            await client.call_tool("process_customer_reply", {"reply_id": "R-1"})
        forbidden = ("approv", "reject", "simulate-send", "release", "/send")
        for _, path in paths:
            self.assertFalse(any(word in path for word in forbidden), path)

    async def test_write_tools_absent_without_write_permission(self):
        import os
        old = os.environ.get("MCP_ENABLE_WRITE_TOOLS")
        os.environ["MCP_ENABLE_WRITE_TOOLS"] = "0"
        try:
            _, server = make(lambda r: httpx.Response(200, json={}))
            async with Client(server) as client:
                names = {t.name for t in (await client.list_tools()).tools}
        finally:
            if old is None:
                os.environ.pop("MCP_ENABLE_WRITE_TOOLS")
            else:
                os.environ["MCP_ENABLE_WRITE_TOOLS"] = old
        self.assertEqual(len(names), 10)
        self.assertFalse({"validate_invoice", "save_collection_draft", "run_collections_sweep",
                          "process_customer_reply"} & names)

    async def test_backend_403_for_agent_is_reported_as_error(self):
        api, server = make(lambda r: httpx.Response(403, json={"detail": "Agent keys cannot approve."}))
        async with Client(server) as client:
            try:
                result = await client.call_tool("validate_invoice", {"invoice_id": "INV-1"})
                self.assertTrue(result.is_error)
            except Exception as error:  # some client versions raise instead
                self.assertIn("403", str(error))

    async def test_latency_and_correlation_id_recorded_in_ms(self):
        api, server = make(lambda r: httpx.Response(200, json={"invoice_id": "INV-1"}))
        async with Client(server) as client:
            await client.call_tool("get_invoice", {"invoice_id": "INV-1"})
        entry = api.tool_metrics[-1]
        self.assertEqual(entry["tool"], "get_invoice")
        self.assertTrue(entry["ok"] and entry["latency_ms"] >= 0 and len(entry["correlation_id"]) == 12)

    async def test_correlation_id_is_sent_to_backend(self):
        seen = {}

        def handler(request):
            seen["id"] = request.headers.get("X-Correlation-ID")
            return httpx.Response(200, json={"invoice_id": "INV-1"})

        api, server = make(handler)
        async with Client(server) as client:
            await client.call_tool("get_invoice", {"invoice_id": "INV-1"})
        self.assertEqual(seen["id"], api.tool_metrics[-1]["correlation_id"])

    async def test_reads_retry_transient_errors_but_writes_do_not(self):
        counts = {"GET": 0, "POST": 0}

        def handler(request):
            counts[request.method] += 1
            if request.method == "GET" and counts["GET"] == 1:
                return httpx.Response(503, json={})
            if request.method == "POST":
                return httpx.Response(503, json={})
            return httpx.Response(200, json={"invoice_id": "INV-1"})

        _, server = make(handler)
        async with Client(server) as client:
            ok = await client.call_tool("get_invoice", {"invoice_id": "INV-1"})
            self.assertFalse(ok.is_error)
            try:
                await client.call_tool("validate_invoice", {"invoice_id": "INV-1"})
            except Exception:
                pass
        self.assertEqual(counts, {"GET": 2, "POST": 1})

    async def test_writes_are_sent_once_and_never_auto_retried(self):
        posts = []

        def handler(request):
            posts.append(request.url.path)
            return httpx.Response(200, json={"drafts_created": 1})

        _, server = make(handler)
        async with Client(server) as client:
            await client.call_tool("run_collections_sweep", {"customer_ids": ["CUST-1"]})
        self.assertEqual(len(posts), 1)

    async def test_sweep_rejects_bad_customer_ids(self):
        calls = []
        _, server = make(lambda r: calls.append(1) or httpx.Response(200, json={}))
        async with Client(server) as client:
            try:
                result = await client.call_tool("run_collections_sweep", {"customer_ids": ["ok", "../x"]})
                self.assertTrue(result.is_error)
            except Exception:
                pass
        self.assertEqual(calls, [])

    async def test_validation_rejects_unsupported_engine_without_backend_call(self):
        calls = []
        api, _ = make(lambda r: calls.append(r) or httpx.Response(200, json={}))

        with self.assertRaises(BackendAPIError):
            await api.validate_invoice("INV-1", "unsupported")

        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
