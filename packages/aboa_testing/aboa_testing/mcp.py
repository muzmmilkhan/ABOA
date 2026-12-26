"""Call MCP servers in-process with a signed agent token (no network)."""

import uuid
from typing import Any

from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from aboa_mcp_kit import META_AGENT_TOKEN, META_IDEMPOTENCY_KEY, MemoryIdempotencyStore, ToolKit
from aboa_testing.identity import test_keys


def test_kit(name: str = "test") -> ToolKit:
    return ToolKit(name, test_keys().verifier(), MemoryIdempotencyStore())


test_kit.__test__ = False  # type: ignore[attr-defined]


async def call(
    server: MCPServer,
    tool: str,
    args: dict[str, Any],
    *,
    tenant_id: uuid.UUID,
    key: str | None = None,
    scopes: list[str] | None = None,
) -> CallToolResult:
    meta: dict[str, Any] = {
        META_AGENT_TOKEN: test_keys().token(scopes or [tool], tenant_id=tenant_id)
    }
    if key:
        meta[META_IDEMPOTENCY_KEY] = key
    async with Client(server) as c:
        return await c.call_tool(tool, args, meta=meta)  # type: ignore[arg-type]
