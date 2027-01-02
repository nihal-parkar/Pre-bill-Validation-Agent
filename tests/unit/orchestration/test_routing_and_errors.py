import asyncio

import pytest

from agents.orchestration import routing
from agents.orchestration.error_handler import classify_error, with_retries
from agents.orchestration.state_manager import StateManager


@pytest.mark.parametrize("text,expected", [
    ("Validate invoice INV-0145", routing.PREBILL),
    ("Is there a price mismatch or duplicate?", routing.PREBILL),
    ("Which customers are overdue?", routing.COLLECTIONS),
    ("Run the daily collections sweep", routing.COLLECTIONS),
    ("The customer replied that they already paid", routing.REPLIES),
    ("hello there", routing.UNKNOWN),
])
def test_routing(text, expected):
    assert routing.route(text)["route"] == expected


def test_approval_and_send_requests_are_refused():
    for text in ("approve invoice INV-1", "send the reminder now", "release it"):
        assert routing.route(text)["refused"]


def test_retry_transient_then_succeed():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("The BillGuard API request timed out.")
        return "ok"

    async def nosleep(_):
        return None

    assert asyncio.run(with_retries(flaky, attempts=3, sleep=nosleep)) == "ok" and calls["n"] == 3


def test_permanent_error_not_retried_and_timeout_classified():
    calls = {"n": 0}

    async def bad():
        calls["n"] += 1
        raise RuntimeError("BillGuard API returned HTTP 404: Invoice not found.")

    with pytest.raises(RuntimeError):
        asyncio.run(with_retries(bad, attempts=3))
    assert calls["n"] == 1
    assert classify_error(asyncio.TimeoutError())["error"]["code"] == "timeout"
    assert classify_error(RuntimeError("Foundry is not configured; model"))["error"]["code"] == "model_error"
    assert classify_error(RuntimeError("x"))["needs_human_review"] is True


def test_state_manager_persists(tmp_path):
    sm = StateManager(tmp_path)
    st = sm.start("PRE_BILL", "INV-1")
    sm.add_step(st, "a", True)
    sm.finish(st, "awaiting_owner_approval")
    loaded = sm.load(st["workflow_id"])
    assert loaded["status"] == "awaiting_owner_approval" and loaded["steps"][0]["name"] == "a"
