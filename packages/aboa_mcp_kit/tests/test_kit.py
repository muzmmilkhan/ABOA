import uuid
from typing import Any

import fakeredis
import pytest
from mcp.client import Client
from mcp.server.mcpserver import Context, MCPServer
from starlette.testclient import TestClient

from aboa_common.agent_identity import AgentClaims
from aboa_mcp_kit import (
    META_AGENT_TOKEN,
    META_IDEMPOTENCY_KEY,
    SIDE_EFFECT,
    MemoryIdempotencyStore,
    RedisIdempotencyStore,
    ToolKit,
    add_health_route,
)
from aboa_testing.identity import test_keys


def build(store: Any) -> tuple[MCPServer, list[str]]:
    calls: list[str] = []
    kit = ToolKit("t", test_keys().verifier(), store)
    server = MCPServer("t")

    @server.tool(name="t.write", annotations=SIDE_EFFECT, structured_output=True)
    async def write(value: str, ctx: Context) -> dict[str, Any]:
        async def h(c: AgentClaims) -> dict[str, Any]:
            calls.append(value)
            return {"n": len(calls), "tenant": str(c.tenant_id)}

        return await kit.run(ctx, "t.write", h, side_effect=True)

    @server.tool(name="t.other", annotations=SIDE_EFFECT, structured_output=True)
    async def other(ctx: Context) -> dict[str, Any]:
        async def h(c: AgentClaims) -> dict[str, Any]:
            return {}

        return await kit.run(ctx, "t.other", h, side_effect=True)

    return server, calls


@pytest.mark.parametrize("backend", ["memory", "redis"])
async def test_side_effect_is_executed_once_per_key(backend: str) -> None:
    store = (
        MemoryIdempotencyStore()
        if backend == "memory"
        else RedisIdempotencyStore(fakeredis.FakeAsyncRedis())
    )
    server, calls = build(store)
    tenant = uuid.uuid4()
    token = test_keys().token(["t.write", "t.other"], tenant_id=tenant)
    async with Client(server) as c:
        meta = {META_AGENT_TOKEN: token, META_IDEMPOTENCY_KEY: "k1"}
        r1 = await c.call_tool("t.write", {"value": "a"}, meta=meta)  # type: ignore[arg-type]
        r2 = await c.call_tool("t.write", {"value": "a"}, meta=meta)  # type: ignore[arg-type]
        assert r1.structured_content == r2.structured_content == {"n": 1, "tenant": str(tenant)}
        r3 = await c.call_tool(
            "t.write",
            {"value": "b"},
            meta={META_AGENT_TOKEN: token, META_IDEMPOTENCY_KEY: "k2"},  # type: ignore[arg-type]
        )
        assert r3.structured_content == {"n": 2, "tenant": str(tenant)}
        reused = await c.call_tool("t.other", {}, meta=meta)  # type: ignore[arg-type]
        assert reused.is_error
        assert "different tool" in reused.content[0].text  # type: ignore[union-attr]
    assert calls == ["a", "b"]


async def test_rejects_missing_token_scope_and_key() -> None:
    server, calls = build(MemoryIdempotencyStore())
    keys = test_keys()
    async with Client(server) as c:
        no_token = await c.call_tool("t.write", {"value": "a"})
        assert no_token.is_error
        assert "unauthorized" in no_token.content[0].text  # type: ignore[union-attr]
        wrong_scope = await c.call_tool(
            "t.write",
            {"value": "a"},
            meta={META_AGENT_TOKEN: keys.token(["t.other"])},  # type: ignore[arg-type]
        )
        assert wrong_scope.is_error
        no_key = await c.call_tool(
            "t.write",
            {"value": "a"},
            meta={META_AGENT_TOKEN: keys.token(["t.write"])},  # type: ignore[arg-type]
        )
        assert no_key.is_error
        assert "idempotency key" in no_key.content[0].text  # type: ignore[union-attr]
    assert calls == []


def test_health_route() -> None:
    server, _ = build(MemoryIdempotencyStore())
    add_health_route(server)
    with TestClient(server.streamable_http_app()) as client:
        resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "server": "t"}
