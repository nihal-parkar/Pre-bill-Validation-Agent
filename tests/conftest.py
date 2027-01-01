"""Safety net: automated tests may not reach the network (so no Azure, Foundry or model calls).

Loopback addresses stay allowed. Live, billable tests must opt in explicitly with
RUN_AZURE_INTEGRATION_TESTS=1 (already the repo's switch for such tests); with it unset
or 0, any attempt to open an outside connection fails the test immediately.
"""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest


# The repository has a separate backend/mcp package for application tools.
# It must not shadow the installed MCP SDK package named "mcp" during tests.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
sys.path[:] = [
    entry
    for entry in sys.path
    if Path(entry or ".").resolve() not in {BACKEND_ROOT, BACKEND_ROOT / "mcp"}
]
import mcp as _mcp_sdk  # noqa: E402, F401
sys.path.insert(0, str(BACKEND_ROOT))

_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "0.0.0.0", "testserver"}


class ExternalNetworkBlocked(RuntimeError):
    pass


def _host_of(address) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0] or "")
    return ""


@pytest.fixture(autouse=True)
def _block_external_network(monkeypatch):
    if os.environ.get("RUN_AZURE_INTEGRATION_TESTS") == "1":
        return

    def refuse(host):
        raise ExternalNetworkBlocked(
            f"Blocked network access to {host!r} during tests. "
            "Mock the client, or set RUN_AZURE_INTEGRATION_TESTS=1 for an approved live test."
        )

    real_connect, real_connect_ex, real_getaddrinfo = (
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo,
    )

    def connect(self, address):
        if self.family != getattr(socket, "AF_UNIX", -1) and _host_of(address) not in _LOCAL_HOSTS:
            refuse(_host_of(address))
        return real_connect(self, address)

    def connect_ex(self, address):
        if self.family != getattr(socket, "AF_UNIX", -1) and _host_of(address) not in _LOCAL_HOSTS:
            refuse(_host_of(address))
        return real_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if str(host or "") not in _LOCAL_HOSTS:
            refuse(host)
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
