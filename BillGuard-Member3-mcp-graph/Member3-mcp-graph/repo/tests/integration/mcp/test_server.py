from __future__ import annotations

import unittest
from pathlib import Path
import sys
from collections.abc import Callable

import httpx
from sdk_compat import Client, StdioServerParameters, MCPServer

from backend_client import BillGuardAPI  # mcp/ folder is on pythonpath (see pytest.ini)
from server import create_server


class BillGuardMCPTests(unittest.IsolatedAsyncioTestCase):
    def _server(
        self, handler: Callable[[httpx.Request], httpx.Response]
    ) -> MCPServer:
        return create_server(
            BillGuardAPI(
                base_url="http://billguard.test",
                api_key="test-key",
                transport=httpx.MockTransport(handler),
            )
        )

    async def test_stdio_server_lists_all_tools(self) -> None:
        project_root = Path(__file__).resolve().parents[3]
        server_params = StdioServerParameters(
            command=sys.executable,
            args=[str(project_root / "mcp" / "server.py")],
            cwd=project_root,
            env={"BILLGUARD_AGENT_API_KEY": "test-key"},
        )

        async with Client(server_params, read_timeout_seconds=10) as client:
            result = await client.list_tools()

        self.assertEqual(
            {tool.name for tool in result.tools},
            {
                "get_invoice", "get_purchase_order", "get_shipment", "get_customer", "get_prediction_history", "get_verified_cases",
                "get_payment_history", "get_overdue_invoices", "get_validation_results",
                "get_collection_status", "validate_invoice", "save_collection_draft",
                "run_collections_sweep", "process_customer_reply",
            },
        )

    async def test_invoice_tool_returns_backend_json(self) -> None:
        payload = {
            "invoice_id": "INV-1",
            "customer_id": "C-1",
            "invoice_number": "1001",
            "po_number": "PO-1",
            "lines": [],
            "shipment": None,
        }

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/api/v1/invoices/INV-1")
            self.assertEqual(request.headers["X-API-Key"], "test-key")
            return httpx.Response(200, json=payload)

        async with Client(self._server(handler)) as client:
            result = await client.call_tool("get_invoice", {"invoice_id": "INV-1"})

        self.assertFalse(result.is_error)
        self.assertEqual(result.structured_content, payload)

    async def test_purchase_order_tool_uses_po_number(self) -> None:
        payload = {
            "po_number": "PO-1",
            "customer_id": "C-1",
            "terms": "Net 30",
            "lines": [{"po_line_id": "POL-1", "quantity": "2"}],
            "freight_included": False,
        }

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/api/v1/purchase-orders/PO-1")
            return httpx.Response(200, json=payload)

        async with Client(self._server(handler)) as client:
            result = await client.call_tool(
                "get_purchase_order", {"po_number": "PO-1"}
            )

        self.assertEqual(result.structured_content, payload)

    async def test_shipment_tool_reads_shipment_from_invoice_details(self) -> None:
        shipment = {
            "shipment_id": "SHIP-1",
            "lines": [{"po_line_id": "POL-1", "quantity": "2"}],
        }

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/api/v1/invoices/INV-1")
            return httpx.Response(
                200,
                json={"invoice_id": "INV-1", "shipment": shipment},
            )

        async with Client(self._server(handler)) as client:
            result = await client.call_tool("get_shipment", {"invoice_id": "INV-1"})

        self.assertEqual(
            result.structured_content,
            {"invoice_id": "INV-1", "shipment": shipment},
        )

    async def test_customer_tool_returns_customer_fields(self) -> None:
        payload = {
            "customer_id": "C-1",
            "customer_name": "Example Customer",
            "region": "West",
            "city": "Example City",
            "country": "US",
            "currency": "USD",
            "historical_avg_days_to_pay": 30,
        }

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/api/v1/customers/C-1")
            return httpx.Response(200, json=payload)

        async with Client(self._server(handler)) as client:
            result = await client.call_tool("get_customer", {"customer_id": "C-1"})

        self.assertEqual(result.structured_content, payload)

    async def test_payment_history_follows_all_api_pages(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.params["invoice_id"], "INV-1")
            offset = int(request.url.params["offset"])
            if offset == 0:
                items = [{"payment_id": f"PAY-{index}"} for index in range(500)]
            else:
                items = [{"payment_id": "PAY-LAST"}]
            return httpx.Response(
                200,
                json={
                    "items": items,
                    "limit": 500,
                    "offset": offset,
                    "count": len(items),
                },
            )

        async with Client(self._server(handler)) as client:
            result = await client.call_tool(
                "get_payment_history", {"invoice_id": "INV-1"}
            )

        self.assertFalse(result.is_error)
        self.assertEqual(result.structured_content["count"], 501)
        self.assertEqual(
            result.structured_content["payments"][-1]["payment_id"], "PAY-LAST"
        )

    async def test_prebill_tool_calls_existing_validate_route(self) -> None:
        payload = {
            "invoice_id": "INV-1",
            "decision": "passed",
            "severity": "none",
            "explanation": "Invoice matches the available evidence.",
            "variances": [],
            "draft_fix": "",
            "calculated_total": "100.00",
            "calculation_working": "100.00",
            "confidence": 1.0,
            "independently_verified": True,
        }

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/v1/invoices/INV-1/validate")
            self.assertEqual(dict(request.url.params), {})
            return httpx.Response(200, json=payload)

        async with Client(self._server(handler)) as client:
            result = await client.call_tool("validate_invoice", {"invoice_id": "INV-1"})

        self.assertFalse(result.is_error)
        self.assertEqual(result.structured_content, payload)

    async def test_prebill_tool_can_select_foundry_engine(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/v1/invoices/INV-1/validate")
            self.assertEqual(request.url.params["engine"], "llm")
            return httpx.Response(200, json={"invoice_id": "INV-1", "engine": "llm"})

        async with Client(self._server(handler)) as client:
            result = await client.call_tool(
                "validate_invoice", {"invoice_id": "INV-1", "engine": "llm"}
            )

        self.assertFalse(result.is_error)
        self.assertEqual(result.structured_content["engine"], "llm")

    async def test_backend_errors_are_reported_to_the_mcp_client(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                404,
                json={"detail": "Invoice not found."},
            )

        async with Client(self._server(handler)) as client:
            result = await client.call_tool("get_invoice", {"invoice_id": "MISSING"})

        self.assertTrue(result.is_error)
        self.assertIn("HTTP 404", result.content[0].text)
        self.assertIn("Invoice not found.", result.content[0].text)

    async def test_missing_auth_is_reported_without_requesting_backend(self) -> None:
        server = create_server(BillGuardAPI())

        async with Client(server) as client:
            result = await client.call_tool("get_customer", {"customer_id": "C-1"})

        self.assertTrue(result.is_error)
        self.assertIn("BILLGUARD_AGENT_API_KEY", result.content[0].text)


if __name__ == "__main__":
    unittest.main()



class BillGuardMCPSafetyTests(unittest.IsolatedAsyncioTestCase):
    def _server(self, handler):
        return create_server(
            BillGuardAPI(base_url="http://billguard.test", api_key="k",
                         transport=httpx.MockTransport(handler))
        )

    async def test_no_tool_can_approve_reject_release_or_send(self) -> None:
        async with Client(self._server(lambda r: httpx.Response(200, json={}))) as client:
            names = {t.name for t in (await client.list_tools()).tools}
        for word in ("approve", "reject", "release", "send", "deliver"):
            self.assertFalse([n for n in names if word in n.lower()], word)

    async def test_no_tool_exposes_owner_feedback_or_learning_decisions(self) -> None:
        """Feedback and learning proposals are owner-only; agents must not reach them through MCP."""
        async with Client(self._server(lambda r: httpx.Response(200, json={}))) as client:
            names = {t.name for t in (await client.list_tools()).tools}
        for word in ("feedback", "learning", "proposal"):
            self.assertFalse([n for n in names if word in n.lower()], word)

    async def test_read_tools_are_annotated_read_only_and_write_tools_are_not(self) -> None:
        async with Client(self._server(lambda r: httpx.Response(200, json={}))) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
        for name in ("get_invoice", "get_overdue_invoices", "get_validation_results", "get_collection_status"):
            self.assertTrue(tools[name].annotations.read_only_hint, name)
        for name in ("validate_invoice", "save_collection_draft", "run_collections_sweep", "process_customer_reply"):
            self.assertFalse(tools[name].annotations.read_only_hint, name)

    async def test_new_read_tools_call_backend_routes(self) -> None:
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.method, request.url.path, dict(request.url.params)))
            return httpx.Response(200, json={"ok": True})

        async with Client(self._server(handler)) as client:
            await client.call_tool("get_overdue_invoices", {"customer_id": "C-1", "bucket": "90+"})
            await client.call_tool("get_validation_results", {"invoice_id": "INV-1"})
            await client.call_tool("get_collection_status", {"invoice_id": "INV-1"})
        self.assertEqual(seen[0], ("GET", "/api/v1/collections/overdue-invoices", {"customer_id": "C-1", "bucket": "90+"}))
        self.assertEqual(seen[1][1], "/api/v1/prebill/invoices/INV-1/review")
        self.assertEqual(seen[2][1], "/api/v1/collections/status/INV-1")

    async def test_save_draft_posts_a_pending_draft_request(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            import json as _json
            captured["path"] = request.url.path
            captured["body"] = _json.loads(request.content)
            return httpx.Response(201, json={"status": "pending"})

        async with Client(self._server(handler)) as client:
            result = await client.call_tool("save_collection_draft", {"draft": {
                "customer_id": "C-1", "invoice_ids": ["INV-1"], "subject": "Reminder",
                "body": "Please pay.", "action": "reminder"}})
        self.assertFalse(result.is_error)
        self.assertEqual(captured["path"], "/api/v1/drafts")
        self.assertEqual(captured["body"]["customer_id"], "C-1")

    async def test_write_tools_can_be_disabled(self) -> None:
        import os
        os.environ["MCP_ENABLE_WRITE_TOOLS"] = "0"
        try:
            async with Client(self._server(lambda r: httpx.Response(200, json={}))) as client:
                names = {t.name for t in (await client.list_tools()).tools}
        finally:
            del os.environ["MCP_ENABLE_WRITE_TOOLS"]
        self.assertNotIn("validate_invoice", names)
        self.assertIn("get_invoice", names)
