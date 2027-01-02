"""Routing ambiguity, workflow states, duplicate prevention, timeouts, history, handoffs, recovery."""

import asyncio

import pytest

from agents.orchestration import routing
from agents.orchestration.state_manager import InvalidTransition, StateManager
from agents.orchestration.workflow import WorkflowRunner


@pytest.mark.parametrize("text,expected", [
    ("Validate INV-12 which is overdue", routing.PREBILL),          # keyword 'overdue' must not hijack validation
    ("Show me overdue accounts and the sweep status", routing.COLLECTIONS),
    ("Customer replied: dispute about freight", routing.REPLIES),
])
def test_stray_keyword_does_not_pick_the_wrong_agent(text, expected):
    assert routing.route(text)["route"] == expected


@pytest.mark.parametrize("text", ["Show overdue invoices and validate prices", "customer disputes price on INV-5"])
def test_ambiguous_requests_ask_instead_of_guessing(text):
    result = routing.route(text)
    assert result["route"] == routing.UNKNOWN and len(result["candidates"]) >= 2 and not result["refused"]


def test_state_transitions_are_enforced(tmp_path):
    sm = StateManager(tmp_path)
    st = sm.start("PRE_BILL", "INV-1")
    sm.finish(st, "awaiting_owner_approval")
    assert st["duration_ms"] is not None and st["duration_ms"] >= 0      # measured, not configured
    with pytest.raises(InvalidTransition):
        sm.finish(st, "needs_human_review")                              # terminal states cannot change
    with pytest.raises(InvalidTransition):
        sm.finish(sm.start("X", "y"), "running")


def test_duplicate_running_workflow_is_not_started_twice(tmp_path):
    sm = StateManager(tmp_path)
    first = sm.start("PRE_BILL", "INV-1", dedupe=True)
    second = sm.start("PRE_BILL", "INV-1", dedupe=True)
    assert second["duplicate"] and second["workflow_id"] == first["workflow_id"]
    assert not sm.start("PRE_BILL", "INV-2", dedupe=True).get("duplicate")


class FakeApi:
    correlation_id = ""

    def __init__(self, fail=None, delay=0.0, category="query"):
        self.calls, self.fail, self.delay, self.category = [], fail, delay, category

    async def get_invoice(self, invoice_id):
        self.calls.append("get_invoice")
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError(self.fail)
        return {"invoice_id": invoice_id, "customer_id": "C1"}

    async def validate_invoice(self, invoice_id):
        self.calls.append("validate")
        return {}

    async def get_validation_results(self, invoice_id):
        return {"decision": "PASS", "release_allowed": True}

    async def process_customer_reply(self, reply_id):
        return {"reply": {"category": self.category, "invoice_id": "INV-1"}, "state_changes": [], "draft_id": None}


def run(coro):
    return asyncio.run(coro)


def test_running_duplicate_request_is_not_executed_twice(tmp_path):
    sm = StateManager(tmp_path)
    sm.start("PRE_BILL", "INV-1")  # still 'running'
    api = FakeApi()
    out = run(WorkflowRunner(api, sm).pre_bill("INV-1"))
    assert out["status"] == "already_running" and api.calls == []


def test_agent_failure_ends_in_human_review_with_history(tmp_path):
    sm = StateManager(tmp_path)
    out = run(WorkflowRunner(FakeApi(fail="BillGuard API returned HTTP 503: unavailable"), sm, retries=2).pre_bill("INV-9"))
    assert out["status"] == "needs_human_review" and out["error"]["retryable"]
    recent = sm.history()
    assert recent[0]["status"] == "needs_human_review" and recent[0]["kind"] == "PRE_BILL"
    assert [s["ok"] for s in sm.load(out["workflow_id"])["steps"]] == [False]


def test_workflow_timeout_is_handled(tmp_path):
    sm = StateManager(tmp_path)
    out = run(WorkflowRunner(FakeApi(delay=1.0), sm, timeout_seconds=0.05).pre_bill("INV-3"))
    assert out["status"] == "needs_human_review" and out["error"]["code"] == "timeout"


def test_successful_workflow_records_step_timing_and_correlation(tmp_path):
    sm = StateManager(tmp_path)
    api = FakeApi()
    out = run(WorkflowRunner(api, sm).pre_bill("INV-4"))
    assert out["status"] == "awaiting_owner_approval" and out["duration_ms"] >= 0
    saved = sm.load(out["workflow_id"])
    assert all(s["duration_ms"] is not None for s in saved["steps"] if s["name"] != "human_approval")
    assert api.correlation_id.startswith("INV-4:wf-") and saved["correlation_id"] == api.correlation_id


def test_dispute_reply_records_handoff_to_prebill(tmp_path):
    sm = StateManager(tmp_path)
    out = run(WorkflowRunner(FakeApi(category="dispute"), sm).customer_reply("R-1"))
    saved = sm.load(out["workflow_id"])
    assert saved["handoffs"] and saved["handoffs"][0]["to"] == "pre_bill"
    assert out["status"] == "awaiting_owner_approval"  # still ends at a human


def test_three_workflows_are_distinct_kinds(tmp_path):
    sm = StateManager(tmp_path)
    r = WorkflowRunner(FakeApi(), sm)
    run(r.pre_bill("INV-5"))
    run(r.customer_reply("R-5"))
    assert {h["kind"] for h in sm.history()} == {"PRE_BILL", "CUSTOMER_REPLIES"}
