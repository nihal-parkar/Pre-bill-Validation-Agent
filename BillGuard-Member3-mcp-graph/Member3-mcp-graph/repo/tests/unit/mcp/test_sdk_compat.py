"""The MCP tools must import on both mcp 1.x (FastMCP) and 2.x (MCPServer). No network."""

import importlib
import sys
import types


def _load_with(fake_server_module):
    sys.modules.pop("sdk_compat", None)
    original = sys.modules.get("mcp.server")
    sys.modules["mcp.server"] = fake_server_module
    try:
        return importlib.import_module("sdk_compat")
    finally:
        if original is not None:
            sys.modules["mcp.server"] = original
        sys.modules.pop("sdk_compat", None)


def test_prefers_mcpserver_when_present():
    fake = types.ModuleType("mcp.server")
    fake.MCPServer = type("MCPServer", (), {})
    fake.FastMCP = type("FastMCP", (), {})
    assert _load_with(fake).MCPServer is fake.MCPServer


def test_falls_back_to_fastmcp_on_mcp_1x():
    fake = types.ModuleType("mcp.server")
    fake.FastMCP = type("FastMCP", (), {})
    assert _load_with(fake).MCPServer is fake.FastMCP
