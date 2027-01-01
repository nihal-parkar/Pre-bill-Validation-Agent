import asyncio

from agents.adk import agent_config as cfg
from agents.adk.collections_agent import build_collections_agent
from agents.adk.prebill_agent import build_prebill_agent
from agents.adk.root_agent import build_root_agent


def test_root_agent_routes_to_two_specialists():
    root = build_root_agent(model="test-model")
    assert [a.name for a in root.sub_agents] == ["prebill_agent", "collections_agent"]


def test_agents_never_get_approve_or_send_tools():
    for tools in (cfg.PREBILL_TOOLS, cfg.COLLECTIONS_TOOLS):
        assert not [t for t in tools if any(w in t for w in ("approve", "reject", "release", "send"))]


def test_instructions_contain_safety_rules():
    for agent in (build_prebill_agent("m"), build_collections_agent("m"), build_root_agent("m")):
        assert "NEVER approve" in agent.instruction


def test_mcp_toolset_lists_filtered_tools_from_real_server(monkeypatch):
    monkeypatch.setenv("BILLGUARD_AGENT_API_KEY", "test")
    toolset = cfg.make_toolset(["get_invoice", "get_overdue_invoices"])

    async def run():
        try:
            return sorted(t.name for t in await toolset.get_tools())
        finally:
            await toolset.close()

    assert asyncio.run(run()) == ["get_invoice", "get_overdue_invoices"]
