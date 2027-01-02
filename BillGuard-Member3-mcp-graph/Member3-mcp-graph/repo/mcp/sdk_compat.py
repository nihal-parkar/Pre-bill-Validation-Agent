"""Compatibility imports for MCP SDK 1.x and 2.x."""
 
from __future__ import annotations
 
from contextlib import AsyncExitStack
from typing import Any

try:
    from mcp.server import MCPServer as MCPServer
except (AttributeError, ImportError):
    from mcp.server import FastMCP as MCPServer

try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    try:
        from mcp.server.fastmcp.exceptions import ToolError
    except ImportError:
        class ToolError(Exception):
            pass
 
try:
    from mcp import Client as Client
    from mcp import StdioServerParameters as StdioServerParameters
except ImportError:
    from mcp.client.session import ClientSession
    from mcp.client.stdio import (
        StdioServerParameters as StdioServerParameters,
        stdio_client,
    )
    from mcp.shared.memory import create_connected_server_and_client_session

    class Client:
        """Small async test/client adapter for MCP 1.30 and in-memory servers."""

        def __init__(
            self,
            server_or_params: Any,
            *,
            read_timeout_seconds: float | None = None,
        ) -> None:
            self._target = server_or_params
            self._read_timeout_seconds = read_timeout_seconds
            self._stack: AsyncExitStack | None = None
            self._session: ClientSession | None = None

        async def __aenter__(self) -> "Client":
            self._stack = AsyncExitStack()
            if isinstance(self._target, StdioServerParameters):
                streams = await self._stack.enter_async_context(
                    stdio_client(self._target)
                )
            else:
                session = await self._stack.enter_async_context(
                    create_connected_server_and_client_session(self._target)
                )
                self._session = session
                await session.initialize()
                return self

            read_stream, write_stream = streams
            from datetime import timedelta

            read_timeout = (
                timedelta(seconds=self._read_timeout_seconds)
                if self._read_timeout_seconds is not None
                else None
            )
            session = await self._stack.enter_async_context(
                ClientSession(read_stream, write_stream, read_timeout_seconds=read_timeout)
            )
            self._session = session
            await session.initialize()
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            if self._stack is not None:
                await self._stack.aclose()

        async def list_tools(self, *args: Any, **kwargs: Any) -> Any:
            return await self._session.list_tools(*args, **kwargs)

        async def call_tool(self, *args: Any, **kwargs: Any) -> Any:
            result = await self._session.call_tool(*args, **kwargs)
            return _NormalizedCallToolResult(result)

        def __getattr__(self, name: str) -> Any:
            if self._session is None:
                raise AttributeError(name)
            return getattr(self._session, name)

class _NormalizedCallToolResult:
    def __init__(self, result: Any) -> None:
        self._result = result
        self.is_error = bool(
            getattr(result, "is_error", getattr(result, "isError", False))
        )
        self.structured_content = getattr(
            result,
            "structured_content",
            getattr(result, "structuredContent", None),
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._result, name)

__all__ = [
    "MCPServer",
    "ToolError",
    "Client",
    "StdioServerParameters",
]