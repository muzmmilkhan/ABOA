"""MCP server for CRM tools (LLD sections 6.1-6.3).

Tools: ``crm.search``, ``crm.get`` (read-only), ``crm.upsert``, ``crm.log_activity``
(side-effecting, idempotent by key). Phase 2 ships the in-memory :class:`MockCrmAdapter`;
HubSpot/Salesforce adapters implement the same :class:`CrmAdapter` protocol in Phase 3.
"""

import asyncio
import itertools
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import UUID

from mcp.server.mcpserver import Context, MCPServer

from aboa_common.agent_identity import AgentClaims
from aboa_mcp_kit import READ_ONLY, SIDE_EFFECT, McpServerSettings, ToolKit

Entity = Literal["contact", "company", "deal"]


class CrmAdapter(Protocol):
    async def search(self, tenant: UUID, entity: Entity, query: str) -> list[dict[str, Any]]: ...
    async def get(self, tenant: UUID, entity: Entity, record_id: str) -> dict[str, Any] | None: ...
    async def upsert(
        self, tenant: UUID, entity: Entity, match_on: dict[str, Any], fields: dict[str, Any]
    ) -> dict[str, Any]: ...
    async def log_activity(
        self, tenant: UUID, record_id: str, kind: str, summary: str
    ) -> dict[str, Any]: ...


@dataclass
class MockCrmAdapter:
    """Tenant-partitioned in-memory CRM. ``executions`` counts provider-side writes, so tests
    can prove a replayed call did not write twice."""

    records: dict[UUID, dict[str, dict[str, Any]]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    activities: dict[UUID, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))
    executions: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    _ids: "itertools.count[int]" = field(default_factory=lambda: itertools.count(1))
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def search(self, tenant: UUID, entity: Entity, query: str) -> list[dict[str, Any]]:
        q = query.lower()
        return [
            r
            for r in self.records[tenant].values()
            if r["entity"] == entity and any(q in str(v).lower() for v in r["fields"].values())
        ]

    async def get(self, tenant: UUID, entity: Entity, record_id: str) -> dict[str, Any] | None:
        r = self.records[tenant].get(record_id)
        return r if r and r["entity"] == entity else None

    async def upsert(
        self, tenant: UUID, entity: Entity, match_on: dict[str, Any], fields: dict[str, Any]
    ) -> dict[str, Any]:
        async with self._lock:
            self.executions["upsert"] += 1
            for r in self.records[tenant].values():
                if r["entity"] == entity and all(
                    r["fields"].get(k) == v for k, v in match_on.items()
                ):
                    r["fields"].update(fields)
                    r["version"] += 1
                    return {**r, "created": False}
            rid = f"{entity}-{next(self._ids)}"
            record = {"id": rid, "entity": entity, "fields": {**match_on, **fields}, "version": 1}
            self.records[tenant][rid] = record
            return {**record, "created": True}

    async def log_activity(
        self, tenant: UUID, record_id: str, kind: str, summary: str
    ) -> dict[str, Any]:
        self.executions["log_activity"] += 1
        activity = {"id": f"act-{next(self._ids)}", "record_id": record_id, "kind": kind}
        self.activities[tenant].append({**activity, "summary": summary})
        return activity


def build_server(adapter: CrmAdapter, kit: ToolKit) -> MCPServer:
    server = MCPServer("aboa-crm", instructions="CRM records and activity logging.")

    @server.tool(name="crm.search", annotations=READ_ONLY, structured_output=True)
    async def crm_search(entity: Entity, query: str, ctx: Context) -> dict[str, Any]:
        """Search CRM records of one entity type by free text."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {"results": await adapter.search(c.tenant_id, entity, query)}

        return await kit.run(ctx, "crm.search", h, side_effect=False)

    @server.tool(name="crm.get", annotations=READ_ONLY, structured_output=True)
    async def crm_get(entity: Entity, record_id: str, ctx: Context) -> dict[str, Any]:
        """Fetch one CRM record."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {"record": await adapter.get(c.tenant_id, entity, record_id)}

        return await kit.run(ctx, "crm.get", h, side_effect=False)

    @server.tool(name="crm.upsert", annotations=SIDE_EFFECT, structured_output=True)
    async def crm_upsert(
        entity: Entity, match_on: dict[str, Any], fields: dict[str, Any], ctx: Context
    ) -> dict[str, Any]:
        """Create or update a record matched on ``match_on``. Side-effecting."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {"record": await adapter.upsert(c.tenant_id, entity, match_on, fields)}

        return await kit.run(ctx, "crm.upsert", h, side_effect=True)

    @server.tool(name="crm.log_activity", annotations=SIDE_EFFECT, structured_output=True)
    async def crm_log_activity(
        record_id: str, kind: str, summary: str, ctx: Context
    ) -> dict[str, Any]:
        """Log an activity (email, call, note) against a record. Side-effecting."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {"activity": await adapter.log_activity(c.tenant_id, record_id, kind, summary)}

        return await kit.run(ctx, "crm.log_activity", h, side_effect=True)

    return server


def main() -> None:  # pragma: no cover
    import anyio

    from aboa_common.telemetry import setup_logging
    from aboa_mcp_kit import kit_from_settings, serve

    settings = McpServerSettings(service_name="mcp-crm", port=8102)
    setup_logging(settings.log_level)
    server = build_server(MockCrmAdapter(), kit_from_settings("crm", settings))
    anyio.run(serve, server, settings)


if __name__ == "__main__":  # pragma: no cover
    main()
