"""Shared plumbing for ABOA MCP tool servers.

Every tool handler goes through :meth:`ToolKit.run`, which:

1. Verifies the agent JWT carried in the request ``_meta`` (``aboa/agent_token``): signature,
   issuer/audience, expiry, and that the tool is in the token's scopes. The tenant comes from
   the token, never from tool arguments.
2. For side-effecting tools, requires an idempotency key (``aboa/idempotency_key``) and returns
   the stored result for a repeated key without calling the provider again (LLD section 6.3).
"""

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from pydantic_settings import SettingsConfigDict
from redis.asyncio import Redis
from starlette.requests import Request
from starlette.responses import JSONResponse

from aboa_common.agent_identity import AgentClaims, AgentTokenError, AgentTokenVerifier
from aboa_common.settings import BaseServiceSettings

log = logging.getLogger(__name__)

META_AGENT_TOKEN = "aboa/agent_token"  # noqa: S105 - metadata key name, not a secret
META_IDEMPOTENCY_KEY = "aboa/idempotency_key"
IDEMPOTENCY_TTL_SECONDS = 30 * 24 * 3600

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
SIDE_EFFECT = ToolAnnotations(read_only_hint=False, idempotent_hint=True, open_world_hint=True)


class IdempotencyStore(Protocol):
    async def get(self, key: str) -> dict[str, Any] | None: ...
    async def put(self, key: str, value: dict[str, Any]) -> None: ...


class MemoryIdempotencyStore:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}

    async def get(self, key: str) -> dict[str, Any] | None:
        return self.data.get(key)

    async def put(self, key: str, value: dict[str, Any]) -> None:
        self.data[key] = value


class RedisIdempotencyStore:
    def __init__(self, redis: Redis, ttl_seconds: int = IDEMPOTENCY_TTL_SECONDS) -> None:
        self.redis = redis
        self.ttl = ttl_seconds

    async def get(self, key: str) -> dict[str, Any] | None:
        raw = await self.redis.get(key)
        return json.loads(raw) if raw else None

    async def put(self, key: str, value: dict[str, Any]) -> None:
        await self.redis.set(key, json.dumps(value, default=str), ex=self.ttl)


def request_meta(ctx: Context) -> Mapping[str, Any]:
    meta = ctx.request_context.meta
    return meta if isinstance(meta, Mapping) else {}


@dataclass
class ToolKit:
    server_name: str
    verifier: AgentTokenVerifier
    idempotency: IdempotencyStore

    def authorize(self, ctx: Context, tool: str) -> AgentClaims:
        try:
            return self.verifier.verify(request_meta(ctx).get(META_AGENT_TOKEN), tool=tool)
        except AgentTokenError as exc:
            log.warning("rejected tool call", extra={"tool": tool, "reason": str(exc)})
            raise ToolError(f"unauthorized: {exc}") from exc

    async def run(
        self,
        ctx: Context,
        tool: str,
        handler: Callable[[AgentClaims], Awaitable[dict[str, Any]]],
        *,
        side_effect: bool,
    ) -> dict[str, Any]:
        claims = self.authorize(ctx, tool)
        if not side_effect:
            return await handler(claims)
        key = request_meta(ctx).get(META_IDEMPOTENCY_KEY)
        if not isinstance(key, str) or not key:
            raise ToolError(f"{tool} is side-effecting and requires an idempotency key")
        store_key = f"idem:{self.server_name}:{claims.tenant_id}:{key}"
        cached = await self.idempotency.get(store_key)
        if cached is not None:
            if cached.get("tool") != tool:
                raise ToolError("idempotency key reused for a different tool")
            return dict(cached["result"])
        result = await handler(claims)
        await self.idempotency.put(store_key, {"tool": tool, "result": result})
        return result


class McpServerSettings(BaseServiceSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    host: str = "0.0.0.0"  # noqa: S104 - container listens on all interfaces
    port: int = 8100
    agent_verify_key_file: str = "/run/aboa/keys/agent-verify.pem"
    # Host headers accepted by the HTTP transport (DNS-rebinding protection).
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost:*", "127.0.0.1:*"])


def add_health_route(server: MCPServer) -> None:
    @server.custom_route("/healthz", methods=["GET"], include_in_schema=False)  # type: ignore[untyped-decorator]
    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "server": server.name})


async def serve(server: MCPServer, settings: McpServerSettings) -> None:  # pragma: no cover
    add_health_route(server)
    await server.run_streamable_http_async(
        host=settings.host,
        port=settings.port,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=settings.allowed_hosts
        ),
    )


def kit_from_settings(server_name: str, settings: McpServerSettings) -> ToolKit:  # pragma: no cover
    from aboa_common.agent_identity import load_key_file

    verifier = AgentTokenVerifier(load_key_file(settings.agent_verify_key_file))
    redis = Redis.from_url(settings.redis_url)
    return ToolKit(server_name, verifier, RedisIdempotencyStore(redis))
