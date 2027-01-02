"""Start the BillGuard MCP server over stdio:  python mcp/server.py

This folder is deliberately NOT a Python package (no __init__.py), so that it can
be called ``mcp/`` without shadowing the real ``mcp`` library. Modules import each
other by bare name, which works because this file puts its own folder on sys.path.
"""

import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from sdk_compat import MCPServer  # noqa: E402  (the real SDK class, 1.x or 2.x)

import auth  # noqa: E402
from backend_client import BillGuardAPI  # noqa: E402
from tools import read_only, write  # noqa: E402


def create_server(api: BillGuardAPI | None = None) -> MCPServer:
    """Create the server: read-only tools always, write tools if permitted."""
    backend = api or BillGuardAPI.from_environment()
    server = MCPServer("BillGuard")
    names = read_only.register(server, backend)
    if auth.WRITE in auth.granted_permissions():
        names += write.register(server, backend)
    for name in names:
        auth.assert_tool_name_allowed(name)
    server.registered_tool_names = names  # type: ignore[attr-defined]
    return server


if __name__ == "__main__":
    create_server().run()
