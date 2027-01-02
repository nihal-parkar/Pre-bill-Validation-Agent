"""Run the three workflows end to end against the real backend app (in-process)."""
import asyncio
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from agents.orchestration.state_manager import StateManager
from agents.orchestration.workflow import WorkflowRunner, load_backend_client


class _ASGIBridge(httpx.AsyncBaseTransport):
    """Lets the async MCP backend client talk to the FastAPI app via TestClient."""

    def __init__(self, client: TestClient):
        self.client = client

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = self.client.request(request.method, str(request.url.path) + (f"?{request.url.query.decode()}" if request.url.query else ""),
                                       headers=dict(request.headers), content=request.content)
        return httpx.Response(response.status_code, headers=response.headers, content=response.content)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "wf.db"))
    monkeypatch.setenv("BILLGUARD_API_KEY", "admin")
    monkeypatch.setenv("BILLGUARD_AGENT_API_KEY", "agent")
    monkeypatch.setenv("OWNER_PASSWORD", "pw")
    import importlib
    import app.config
    importlib.reload(app.config)
    import app.main
    importlib.reload(app.main)
    with TestClient(app.main.create_app()) as client:
        bc = load_backend_client()
        api = bc.BillGuardAPI(base_url="http://testserver", api_key="agent", transport=_ASGIBridge(client))
        yield WorkflowRunner(api, StateManager(tmp_path / "wf")), client


def test_pre_bill_workflow_stops_for_owner(env):
    runner, client = env
    out = asyncio.run(runner.pre_bill("INV-0145"))
    assert out["status"] == "awaiting_owner_approval" and out["needs_human_review"]
    assert out["result"]["decision"] == "HOLD"
    assert out["workflow_id"].startswith("wf-")
    # the agent did not release anything
    assert client.get("/api/v1/approvals", headers={"X-API-Key": "agent"}).json()["count"] == 0


def test_collections_workflow_creates_pending_drafts_only(env):
    runner, client = env
    out = asyncio.run(runner.collections())
    assert out["result"]["drafts_created"] > 0
    drafts = client.get("/api/v1/drafts", headers={"X-API-Key": "agent"}).json()["items"]
    assert drafts and all(d["status"] == "pending" for d in drafts), {d["status"] for d in drafts}
    again = asyncio.run(runner.collections())
    assert again["result"]["drafts_created"] == 0  # completed/pending steps are not repeated


def test_customer_reply_workflow(env):
    runner, _ = env
    out = asyncio.run(runner.customer_reply("REPLY-005"))
    assert out["result"]["category"] == "promise_to_pay"
    assert any("promise" in c.lower() for c in out["result"]["state_changes"])


def test_failed_step_goes_to_human_review(env):
    runner, _ = env
    out = asyncio.run(runner.pre_bill("INV-DOES-NOT-EXIST"))
    assert out["status"] == "needs_human_review" and out["error"]["code"] == "tool_error"
