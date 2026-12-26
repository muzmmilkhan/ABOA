"""MCP server for knowledge-base search (``kb.search``, read-only).

Phase 2 ships :class:`MockKnowledgeAdapter`, a keyword scorer over a tiny placeholder corpus
so the runtime can be exercised end to end. The placeholder entries describe no real product;
Phase 3 replaces this adapter with hybrid pgvector + full-text retrieval (LLD section 7.2) over
the tenant's uploaded documents.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from mcp.server.mcpserver import Context, MCPServer

from aboa_common.agent_identity import AgentClaims
from aboa_mcp_kit import READ_ONLY, McpServerSettings, ToolKit

PLACEHOLDER_CORPUS: list[dict[str, Any]] = [
    {
        "chunk_id": "placeholder-1",
        "document": "PLACEHOLDER - integrations",
        "text": "Placeholder entry for runtime tests: CRM integrations such as HubSpot and "
        "Salesforce. Replace with real product documentation.",
    },
    {
        "chunk_id": "placeholder-2",
        "document": "PLACEHOLDER - onboarding",
        "text": "Placeholder entry for runtime tests: onboarding timeline and sales team "
        "setup. Replace with real product documentation.",
    },
]

_WORD = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) > 2}


class KnowledgeAdapter(Protocol):
    async def search(self, tenant: UUID, query: str, k: int) -> list[dict[str, Any]]: ...


@dataclass
class MockKnowledgeAdapter:
    corpus: list[dict[str, Any]] = field(default_factory=lambda: list(PLACEHOLDER_CORPUS))

    async def search(self, tenant: UUID, query: str, k: int) -> list[dict[str, Any]]:
        q = _tokens(query)
        scored = []
        for chunk in self.corpus:
            overlap = len(q & _tokens(chunk["text"]))
            if overlap:
                scored.append({**chunk, "score": round(overlap / max(len(q), 1), 3)})
        scored.sort(key=lambda c: (-c["score"], c["chunk_id"]))
        return scored[:k]


def build_server(adapter: KnowledgeAdapter, kit: ToolKit) -> MCPServer:
    server = MCPServer("aboa-knowledge", instructions="Search the tenant knowledge base.")

    @server.tool(name="kb.search", annotations=READ_ONLY, structured_output=True)
    async def kb_search(query: str, ctx: Context, k: int = 6) -> dict[str, Any]:
        """Return the top-k knowledge chunks for a query, with scores and chunk ids."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {"chunks": await adapter.search(c.tenant_id, query, max(1, min(k, 20)))}

        return await kit.run(ctx, "kb.search", h, side_effect=False)

    return server


def main() -> None:  # pragma: no cover
    import anyio

    from aboa_common.telemetry import setup_logging
    from aboa_mcp_kit import kit_from_settings, serve

    settings = McpServerSettings(service_name="mcp-knowledge", port=8103)
    setup_logging(settings.log_level)
    server = build_server(MockKnowledgeAdapter(), kit_from_settings("knowledge", settings))
    anyio.run(serve, server, settings)


if __name__ == "__main__":  # pragma: no cover
    main()
