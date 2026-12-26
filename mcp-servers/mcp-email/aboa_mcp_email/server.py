"""MCP server for email tools (LLD section 6.1).

Tools: ``email.get``, ``email.list`` (read-only), ``email.draft``, ``email.send``
(side-effecting, idempotent by key). Phase 2 ships :class:`MockEmailAdapter`, a per-tenant
in-memory mailbox seeded with synthetic inquiries; Gmail/Graph adapters arrive in Phase 3.
"""

import itertools
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from aboa_common.agent_identity import AgentClaims
from aboa_mcp_kit import READ_ONLY, SIDE_EFFECT, McpServerSettings, ToolKit

# Synthetic sample inbox (clearly fictional senders); every tenant's mock mailbox starts here.
SAMPLE_INBOX: list[dict[str, Any]] = [
    {
        "id": "msg-demo-1",
        "thread_id": "thr-demo-1",
        "from": {"name": "Dana Example", "email": "dana@northwind.example"},
        "to": ["sales@aboa.local"],
        "subject": "Interested in your platform for our sales team",
        "body_text": (
            "Hi, I'm Head of Sales Ops at Northwind Logistics (about 400 employees). We're "
            "evaluating tools to automate lead follow-up and CRM updates. Could you share how "
            "your product works with HubSpot?"
        ),
        "received_at": "2026-12-01T09:30:00Z",
    },
    {
        "id": "msg-demo-2",
        "thread_id": "thr-demo-2",
        "from": {"name": "Sam Sample", "email": "sam@contoso.example"},
        "to": ["sales@aboa.local"],
        "subject": "Need a solution before Q1",
        "body_text": (
            "We need something live before our Q1 kickoff in six weeks. 25 reps, Salesforce "
            "shop. Budget is approved. Who can I talk to this week?"
        ),
        "received_at": "2026-12-02T14:05:00Z",
    },
]


class EmailAdapter(Protocol):
    async def get(self, tenant: UUID, message_id: str) -> dict[str, Any] | None: ...
    async def list_messages(self, tenant: UUID, query: str, limit: int) -> list[dict[str, Any]]: ...
    async def draft(
        self, tenant: UUID, to: list[str], subject: str, body_text: str, thread_id: str | None
    ) -> dict[str, Any]: ...
    async def send(self, tenant: UUID, draft_id: str) -> dict[str, Any]: ...


@dataclass
class MockEmailAdapter:
    inbox: dict[UUID, dict[str, dict[str, Any]]] = field(default_factory=dict)
    drafts: dict[UUID, dict[str, dict[str, Any]]] = field(default_factory=lambda: defaultdict(dict))
    sent: dict[UUID, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))
    executions: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    _ids: "itertools.count[int]" = field(default_factory=lambda: itertools.count(1))

    def _box(self, tenant: UUID) -> dict[str, dict[str, Any]]:
        if tenant not in self.inbox:
            self.inbox[tenant] = {m["id"]: dict(m) for m in SAMPLE_INBOX}
        return self.inbox[tenant]

    async def get(self, tenant: UUID, message_id: str) -> dict[str, Any] | None:
        return self._box(tenant).get(message_id)

    async def list_messages(self, tenant: UUID, query: str, limit: int) -> list[dict[str, Any]]:
        q = query.lower()
        hits = [
            {k: m[k] for k in ("id", "thread_id", "from", "subject", "received_at")}
            for m in self._box(tenant).values()
            if q in m["subject"].lower() or q in m["body_text"].lower()
        ]
        return hits[:limit]

    async def draft(
        self, tenant: UUID, to: list[str], subject: str, body_text: str, thread_id: str | None
    ) -> dict[str, Any]:
        self.executions["draft"] += 1
        draft: dict[str, Any] = {
            "id": f"draft-{next(self._ids)}",
            "to": to,
            "subject": subject,
            "body_text": body_text,
            "thread_id": thread_id,
        }
        self.drafts[tenant][draft["id"]] = draft
        return {"id": draft["id"], "thread_id": thread_id}

    async def send(self, tenant: UUID, draft_id: str) -> dict[str, Any]:
        draft = self.drafts[tenant].pop(draft_id, None)
        if draft is None:
            raise ToolError(f"unknown draft {draft_id}")
        self.executions["send"] += 1
        sent = {"message_id": f"sent-{next(self._ids)}", "sent_at": datetime.now(UTC).isoformat()}
        self.sent[tenant].append({**draft, **sent})
        return sent


def build_server(adapter: EmailAdapter, kit: ToolKit) -> MCPServer:
    server = MCPServer("aboa-email", instructions="Read inbound email; draft and send replies.")

    @server.tool(name="email.get", annotations=READ_ONLY, structured_output=True)
    async def email_get(message_id: str, ctx: Context) -> dict[str, Any]:
        """Fetch one message by id."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            msg = await adapter.get(c.tenant_id, message_id)
            if msg is None:
                raise ToolError(f"message {message_id} not found")
            return {"message": msg}

        return await kit.run(ctx, "email.get", h, side_effect=False)

    @server.tool(name="email.list", annotations=READ_ONLY, structured_output=True)
    async def email_list(ctx: Context, query: str = "", limit: int = 20) -> dict[str, Any]:
        """List messages matching a free-text query (subject or body)."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {
                "messages": await adapter.list_messages(c.tenant_id, query, max(1, min(limit, 100)))
            }

        return await kit.run(ctx, "email.list", h, side_effect=False)

    @server.tool(name="email.draft", annotations=SIDE_EFFECT, structured_output=True)
    async def email_draft(
        to: list[str], subject: str, body_text: str, ctx: Context, thread_id: str | None = None
    ) -> dict[str, Any]:
        """Create a draft reply. Side-effecting (creates a provider draft)."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {"draft": await adapter.draft(c.tenant_id, to, subject, body_text, thread_id)}

        return await kit.run(ctx, "email.draft", h, side_effect=True)

    @server.tool(name="email.send", annotations=SIDE_EFFECT, structured_output=True)
    async def email_send(draft_id: str, ctx: Context) -> dict[str, Any]:
        """Send a previously created and approved draft. Side-effecting."""

        async def h(c: AgentClaims) -> dict[str, Any]:
            return {"sent": await adapter.send(c.tenant_id, draft_id)}

        return await kit.run(ctx, "email.send", h, side_effect=True)

    return server


def main() -> None:  # pragma: no cover
    import anyio

    from aboa_common.telemetry import setup_logging
    from aboa_mcp_kit import kit_from_settings, serve

    settings = McpServerSettings(service_name="mcp-email", port=8101)
    setup_logging(settings.log_level)
    server = build_server(MockEmailAdapter(), kit_from_settings("email", settings))
    anyio.run(serve, server, settings)


if __name__ == "__main__":  # pragma: no cover
    main()
