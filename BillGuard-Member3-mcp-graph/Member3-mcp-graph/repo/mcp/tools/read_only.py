"""Read-only MCP tools. They never change any record."""

from __future__ import annotations

from typing import Any

from sdk_compat import MCPServer

import auth
from backend_client import READ_ONLY_ANNOTATIONS, BillGuardAPI, call_tool


def register(server: MCPServer, api: BillGuardAPI) -> list[str]:
    auth.require(auth.READ)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_invoice(invoice_id: str) -> dict[str, Any]:
        """Get invoice details (lines, PO, shipment, acceptance) by invoice_id."""
        return await call_tool(api.get_invoice(invoice_id), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_purchase_order(po_number: str) -> dict[str, Any]:
        """Get purchase order details by po_number."""
        return await call_tool(api.get_purchase_order(po_number), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_shipment(invoice_id: str) -> dict[str, Any]:
        """Get the shipment record that supports an invoice."""
        return await call_tool(api.get_shipment(invoice_id), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_customer(customer_id: str) -> dict[str, Any]:
        """Get customer details by customer_id."""
        return await call_tool(api.get_customer(customer_id), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_payment_history(invoice_id: str) -> dict[str, Any]:
        """Get all payments recorded for an invoice."""
        return await call_tool(api.get_payment_history(invoice_id), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_overdue_invoices(customer_id: str | None = None, bucket: str | None = None) -> dict[str, Any]:
        """List overdue invoices with days overdue and ageing bucket; optional customer_id / bucket (1-30, 31-60, 61-90, 90+)."""
        return await call_tool(api.get_overdue_invoices(customer_id, bucket), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_validation_results(invoice_id: str) -> dict[str, Any]:
        """Get the latest saved Pre-Bill validation review (decision, variances, evidence) for an invoice."""
        return await call_tool(api.get_validation_results(invoice_id), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_prediction_history(invoice_id: str) -> dict[str, Any]:
        """Past validation predictions for an invoice (engine, decision, codes, routing, token estimate). Read only."""
        return await call_tool(api.get_prediction_history(invoice_id), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_verified_cases(invoice_id: str) -> dict[str, Any]:
        """A few owner-verified past cases of the SAME customer, as supporting reference only. Cannot create labels."""
        return await call_tool(api.get_verified_cases(invoice_id), api)

    @server.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_status(invoice_id: str) -> dict[str, Any]:
        """Get collection status of an invoice: balance, days overdue, paid?, dispute, promise, steps already taken."""
        return await call_tool(api.get_collection_status(invoice_id), api)

    return ["get_invoice", "get_purchase_order", "get_shipment", "get_customer",
            "get_payment_history", "get_overdue_invoices", "get_validation_results",
            "get_collection_status", "get_prediction_history", "get_verified_cases"]
