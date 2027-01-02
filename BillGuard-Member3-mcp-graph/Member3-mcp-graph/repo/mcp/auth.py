"""Permission checks for MCP tools.

Tools are split into read-only and write tools. Write tools only create *pending*
drafts or save review-state results; no tool can approve, reject, release or send.
The backend enforces the same rule: the agent API key has no APPROVE capability.
"""

from __future__ import annotations

import os

READ = "read"
WRITE = "write"

# Names that must never be exposed as MCP tools.
FORBIDDEN_TOOL_WORDS = ("approve", "reject", "release", "send", "deliver")


class PermissionDenied(Exception):
    """Raised when a tool needs a permission the server was not granted."""


def granted_permissions() -> set[str]:
    """Read-only is always granted; write needs MCP_ENABLE_WRITE_TOOLS=1 (default)."""
    permissions = {READ}
    if os.getenv("MCP_ENABLE_WRITE_TOOLS", "1") == "1":
        permissions.add(WRITE)
    return permissions


def require(permission: str, granted: set[str] | None = None) -> None:
    if permission not in (granted if granted is not None else granted_permissions()):
        raise PermissionDenied(f"The '{permission}' permission is not enabled for this MCP server.")


def assert_tool_name_allowed(name: str) -> None:
    lowered = name.lower()
    if any(word in lowered for word in FORBIDDEN_TOOL_WORDS):
        raise PermissionDenied(f"Tool name '{name}' implies approval or sending, which agents may never do.")
