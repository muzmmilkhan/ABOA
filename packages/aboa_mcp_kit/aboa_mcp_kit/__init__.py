"""Shared MCP server plumbing for ABOA tool servers."""

from aboa_mcp_kit.kit import (
    META_AGENT_TOKEN,
    META_IDEMPOTENCY_KEY,
    READ_ONLY,
    SIDE_EFFECT,
    IdempotencyStore,
    McpServerSettings,
    MemoryIdempotencyStore,
    RedisIdempotencyStore,
    ToolKit,
    add_health_route,
    kit_from_settings,
    serve,
)

__version__ = "0.1.0"

__all__ = [
    "META_AGENT_TOKEN",
    "META_IDEMPOTENCY_KEY",
    "READ_ONLY",
    "SIDE_EFFECT",
    "IdempotencyStore",
    "McpServerSettings",
    "MemoryIdempotencyStore",
    "RedisIdempotencyStore",
    "ToolKit",
    "add_health_route",
    "kit_from_settings",
    "serve",
]
