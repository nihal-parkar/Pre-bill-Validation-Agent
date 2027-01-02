"""Write MCP tools. They only save validation results or create PENDING drafts.

No tool here approves, rejects, releases an invoice or sends a message; those
actions belong to the signed-in human owner in the Approval Center.
"""

from __future__ import annotations

from typing import Any, Literal

from sdk_compat import MCPServer

import auth
from backend_client import WRITE_ANNOTATIONS, BillGuardAPI, call_tool
from schemas import DraftInput


def register(server: MCPServer, api: BillGuardAPI) -> list[str]:
    auth.require(auth.WRITE)

    @server.tool(annotations=WRITE_ANNOTATIONS)
    async def validate_invoice(
        invoice_id: str, engine: Literal["rules", "llm"] = "rules"
    ) -> dict[str, Any]:
        """Run Pre-Bill validation with rules (default) or the Foundry-routed LLM. Saves the review result; does not release the invoice."""
        auth.require(auth.WRITE)  # checked on every call, not only at registration
        return await call_tool(api.validate_invoice(invoice_id, engine), api)

    @server.tool(annotations=WRITE_ANNOTATIONS)
    async def save_collection_draft(draft: DraftInput) -> dict[str, Any]:
        """Save a collections message as a PENDING draft for owner approval. Nothing is sent."""
        auth.require(auth.WRITE)  # checked on every call, not only at registration
        return await call_tool(api.save_collection_draft(draft.model_dump(mode="json")), api)

    @server.tool(annotations=WRITE_ANNOTATIONS)
    async def run_collections_sweep(customer_ids: list[str] | None = None) -> dict[str, Any]:
        """Run the collections sweep: creates pending reminder drafts for overdue accounts. Nothing is sent."""
        auth.require(auth.WRITE)  # checked on every call, not only at registration
        return await call_tool(api.run_collections_sweep(customer_ids), api)

    @server.tool(annotations=WRITE_ANNOTATIONS)
    async def process_customer_reply(reply_id: str) -> dict[str, Any]:
        """Classify a customer reply and update collection state (promise, dispute -> Pre-Bill recheck, payment verification)."""
        auth.require(auth.WRITE)  # checked on every call, not only at registration
        return await call_tool(api.process_customer_reply(reply_id), api)

    return ["validate_invoice", "save_collection_draft", "run_collections_sweep", "process_customer_reply"]
