"""In-process runtime wiring for tests and local experiments (no Postgres, no network).

The three Phase 2 MCP servers run in-process behind the real MCP client, with real agent-token
verification and server-side idempotency; the gateway, policy, node contract, runner and worker
are the production classes. Only the persistence backends are swapped (``MemoryRuntimeStore``,
LangGraph ``InMemorySaver``, a fake Redis), and each can be replaced by the real one.
"""

from dataclasses import dataclass, field
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from redis.asyncio import Redis

from aboa_agents.graphs.registry import DEFAULT_GRAPHS, GraphSpec
from aboa_agents.runtime.gateway import ToolGateway
from aboa_agents.runtime.node import EventSink, NullSink
from aboa_agents.runtime.runner import WorkflowRunner
from aboa_agents.runtime.store import MemoryRuntimeStore, RuntimeStore
from aboa_agents.runtime.transport import McpToolTransport, ToolTransport
from aboa_agents.runtime.worker import Worker
from aboa_common.agent_identity import AgentTokenIssuer, AgentTokenVerifier, generate_keypair
from aboa_mcp_crm.server import MockCrmAdapter
from aboa_mcp_crm.server import build_server as build_crm
from aboa_mcp_email.server import MockEmailAdapter
from aboa_mcp_email.server import build_server as build_email
from aboa_mcp_kit import MemoryIdempotencyStore, ToolKit
from aboa_mcp_knowledge.server import MockKnowledgeAdapter
from aboa_mcp_knowledge.server import build_server as build_kb


@dataclass
class LocalStack:
    redis: Redis
    store: RuntimeStore = field(default_factory=MemoryRuntimeStore)
    checkpointer: BaseCheckpointSaver[Any] = field(default_factory=InMemorySaver)
    crm: MockCrmAdapter = field(default_factory=MockCrmAdapter)
    email: MockEmailAdapter = field(default_factory=MockEmailAdapter)
    kb: MockKnowledgeAdapter = field(default_factory=MockKnowledgeAdapter)
    graphs: dict[str, GraphSpec] = field(default_factory=lambda: dict(DEFAULT_GRAPHS))
    keys: tuple[bytes, bytes] = field(default_factory=generate_keypair)
    # Server-side idempotency stores belong to the MCP servers and survive worker restarts.
    idempotency: dict[str, MemoryIdempotencyStore] = field(
        default_factory=lambda: {d: MemoryIdempotencyStore() for d in ("email", "crm", "kb")}
    )

    def __post_init__(self) -> None:
        verifier = AgentTokenVerifier(self.keys[1])
        self.servers = {
            "email": build_email(self.email, ToolKit("email", verifier, self.idempotency["email"])),
            "crm": build_crm(self.crm, ToolKit("crm", verifier, self.idempotency["crm"])),
            "kb": build_kb(self.kb, ToolKit("knowledge", verifier, self.idempotency["kb"])),
        }

    @property
    def memory(self) -> MemoryRuntimeStore:
        assert isinstance(self.store, MemoryRuntimeStore)
        return self.store

    def transport(self) -> McpToolTransport:
        return McpToolTransport(self.servers)

    def gateway(self, transport: ToolTransport | None = None) -> ToolGateway:
        return ToolGateway(
            self.store, transport or self.transport(), AgentTokenIssuer(self.keys[0])
        )

    def runner(
        self, *, transport: ToolTransport | None = None, events: EventSink | None = None
    ) -> WorkflowRunner:
        """A fresh runner, like a newly started worker process (shares only durable state)."""
        return WorkflowRunner(
            store=self.store,
            gateway=self.gateway(transport),
            checkpointer=self.checkpointer,
            events=events or NullSink(),
            graphs=self.graphs,
        )

    def worker(self, name: str, runner: WorkflowRunner | None = None, **kwargs: Any) -> Worker:
        return Worker(self.redis, runner or self.runner(), consumer=name, **kwargs)
