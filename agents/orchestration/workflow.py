"""The three BillGuard workflows, run deterministically through the backend/MCP client.

Each workflow stops at human approval. None of them approves, releases or sends
anything; the final status is ``awaiting_owner_approval`` or ``needs_human_review``.
The LLM agents (agents/adk) call the same MCP tools; this module is the model-free path
used for demos, scheduling and tests.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

from .error_handler import classify_error, with_retries
from .state_manager import StateManager

_MCP_DIR = str(Path(__file__).resolve().parents[2] / "mcp")


def load_backend_client():
    """Import mcp/backend_client.py (mcp/ is a plain folder, not a package)."""
    if _MCP_DIR not in sys.path:
        sys.path.insert(0, _MCP_DIR)
    import backend_client  # type: ignore

    return backend_client


class WorkflowRunner:
    def __init__(self, api: Any, state: StateManager | None = None, retries: int = 2,
                 timeout_seconds: float | None = None) -> None:
        self.api = api
        self.state = state or StateManager()
        self.retries = retries
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else float(
            os.getenv("BILLGUARD_WORKFLOW_TIMEOUT_SECONDS", "300") or 300)

    async def _step(self, st: dict, name: str, call) -> Any:
        started = time.monotonic()
        try:
            result = await with_retries(call, attempts=self.retries, base_delay=0.2)
        except Exception as error:  # noqa: BLE001
            info = classify_error(error)
            self.state.add_step(st, name, False, info["error"], round((time.monotonic() - started) * 1000, 2))
            raise _StepFailed(info) from error
        self.state.add_step(st, name, True, _summary(result), round((time.monotonic() - started) * 1000, 2))
        return result

    async def _run(self, kind: str, subject: str, body) -> dict[str, Any]:
        st = self.state.start(kind, subject, dedupe=True)
        if st.get("duplicate"):  # an identical workflow is already running: do not execute it twice
            return {"workflow_id": st["workflow_id"], "status": "already_running", "duplicate": True,
                    "steps": st["steps"], "result": None, "needs_human_review": False}
        if hasattr(self.api, "correlation_id"):
            self.api.correlation_id = st["correlation_id"]
        try:
            result, status = await asyncio.wait_for(body(st), timeout=self.timeout_seconds)
        except _StepFailed as failed:
            self.state.finish(st, "needs_human_review")
            return {"workflow_id": st["workflow_id"], "status": "needs_human_review", "steps": st["steps"],
                    "result": None, "error": failed.info["error"], "needs_human_review": True,
                    "duration_ms": st["duration_ms"]}
        except asyncio.TimeoutError:
            self.state.add_step(st, "workflow_timeout", False, f"No result within {self.timeout_seconds} s")
            self.state.finish(st, "needs_human_review")
            return {"workflow_id": st["workflow_id"], "status": "needs_human_review", "steps": st["steps"],
                    "result": None, "needs_human_review": True, "duration_ms": st["duration_ms"],
                    "error": {"code": "timeout", "message": "The workflow timed out.", "retryable": True}}
        self.state.finish(st, status)
        return {"workflow_id": st["workflow_id"], "status": status, "steps": st["steps"],
                "result": result, "needs_human_review": True, "duration_ms": st["duration_ms"]}

    async def pre_bill(self, invoice_id: str) -> dict[str, Any]:
        async def body(st):
            invoice = await self._step(st, "retrieve_invoice_and_documents", lambda: self.api.get_invoice(invoice_id))
            await self._step(st, "validate_pre_bill_rules", lambda: self.api.validate_invoice(invoice_id))
            review = await self._step(st, "compare_po_shipment_acceptance_contract",
                                      lambda: self.api.get_validation_results(invoice_id))
            decision = review.get("decision")
            self.state.add_step(st, "human_approval", True,
                                "Waiting for the owner in the Approval Center; the agent cannot approve.")
            return ({"invoice_id": invoice_id, "customer_id": invoice.get("customer_id"), "decision": decision,
                     "severity": review.get("severity"), "explanation": review.get("explanation"),
                     "recommended_correction": review.get("recommended_correction"),
                     "release_allowed": review.get("release_allowed")}, "awaiting_owner_approval")
        return await self._run("PRE_BILL", invoice_id, body)

    async def collections(self, customer_ids: list[str] | None = None) -> dict[str, Any]:
        async def body(st):
            overdue = await self._step(st, "retrieve_overdue_invoices", lambda: self.api.get_overdue_invoices())
            sweep = await self._step(st, "assess_prioritise_and_draft", lambda: self.api.run_collections_sweep(customer_ids))
            self.state.add_step(st, "human_approval", True, "Drafts are pending; nothing is sent until the owner approves.")
            return ({"overdue_invoices": overdue.get("count"), "drafts_created": sweep.get("drafts_created"),
                     "draft_ids": sweep.get("draft_ids"), "escalations": sweep.get("escalations")},
                    "awaiting_owner_approval")
        return await self._run("COLLECTIONS", ",".join(customer_ids or ["all"]), body)

    async def customer_reply(self, reply_id: str) -> dict[str, Any]:
        async def body(st):
            result = await self._step(st, "classify_verify_and_update_state",
                                      lambda: self.api.process_customer_reply(reply_id))
            self.state.add_step(st, "human_approval", True, "Any outgoing message is a pending draft.")
            reply = result.get("reply", {})
            if reply.get("category") == "dispute":  # explicit hand-off: the dispute is rechecked by Pre-Bill
                self.state.add_handoff(st, "customer_replies", "pre_bill", f"Dispute on {reply.get('invoice_id')}")
            return ({"category": reply.get("category"), "state_changes": result.get("state_changes"),
                     "draft_id": result.get("draft_id"),
                     "recommended_action": reply.get("recommended_action")}, "awaiting_owner_approval")
        return await self._run("CUSTOMER_REPLIES", reply_id, body)


class _StepFailed(Exception):
    def __init__(self, info: dict) -> None:
        super().__init__(info["error"]["message"])
        self.info = info


def _summary(result: Any) -> Any:
    if isinstance(result, dict):
        return {k: result[k] for k in list(result)[:6] if not isinstance(result[k], (list, dict))}
    return str(result)[:200]
