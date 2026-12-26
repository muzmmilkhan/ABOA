"""How the gateway reaches tool servers.

``McpToolTransport`` routes a dotted tool name to the MCP server for its domain (``crm.upsert``
-> ``crm``) and passes the agent token and idempotency key in the request ``_meta``. A target is
either a streamable-HTTP URL (deployed) or an in-process ``MCPServer`` (tests).
"""

import logging
from collections.abc import Mapping
from typing import Any, Protocol

from mcp.client import Client
from mcp.server.mcpserver import MCPServer

from aboa_agents.runtime.errors import ToolCallFailed, TransientError, UnknownTool
from aboa_mcp_kit import META_AGENT_TOKEN, META_IDEMPOTENCY_KEY

log = logging.getLogger(__name__)


def tool_domain(tool: str) -> str:
    return tool.split(".", 1)[0]


class ToolTransport(Protocol):
    async def input_schema(self, tool: str) -> dict[str, Any]:
        """JSON Schema for the tool's arguments; raises UnknownTool if the server lacks it."""
        ...

    async def call(
        self, tool: str, args: dict[str, Any], *, agent_token: str, idempotency_key: str
    ) -> dict[str, Any]: ...


class McpToolTransport:
    def __init__(
        self, servers: Mapping[str, MCPServer | str], *, timeout_seconds: float = 30.0
    ) -> None:
        self.servers = dict(servers)
        self.timeout = timeout_seconds
        self._schemas: dict[str, dict[str, dict[str, Any]]] = {}

    def _target(self, tool: str) -> MCPServer | str:
        domain = tool_domain(tool)
        if domain not in self.servers:
            raise UnknownTool(f"no MCP server configured for tool domain {domain!r}")
        return self.servers[domain]

    async def input_schema(self, tool: str) -> dict[str, Any]:
        domain = tool_domain(tool)
        if domain not in self._schemas:
            target = self._target(tool)
            try:
                async with Client(target, read_timeout_seconds=self.timeout) as client:
                    listed = await client.list_tools()
            except Exception as exc:  # connection/protocol failure (may be an ExceptionGroup)
                raise TransientError(f"listing tools for {domain!r} failed: {exc!r}") from exc
            self._schemas[domain] = {t.name: dict(t.input_schema) for t in listed.tools}
        schema = self._schemas[domain].get(tool)
        if schema is None:
            raise UnknownTool(f"tool {tool!r} is not offered by the {domain!r} server")
        return schema

    async def call(
        self, tool: str, args: dict[str, Any], *, agent_token: str, idempotency_key: str
    ) -> dict[str, Any]:
        target = self._target(tool)
        meta: dict[str, Any] = {
            META_AGENT_TOKEN: agent_token,
            META_IDEMPOTENCY_KEY: idempotency_key,
        }
        try:
            async with Client(target, read_timeout_seconds=self.timeout) as client:
                result = await client.call_tool(tool, args, meta=meta)  # type: ignore[arg-type]
        except Exception as exc:  # connection/protocol failure; tool errors arrive as is_error
            raise TransientError(f"calling {tool} failed: {exc!r}") from exc
        text = " ".join(getattr(c, "text", "") for c in result.content).strip()
        if result.is_error:
            raise ToolCallFailed(f"{tool}: {text or 'tool returned an error'}")
        if result.structured_content is not None:
            return dict(result.structured_content)
        return {"text": text}
