"""Realtime UI events over Redis pub/sub, one channel per tenant (``pubsub:tenant:{id}``)."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field
from redis.asyncio import Redis


def tenant_channel(tenant_id: UUID | str) -> str:
    return f"pubsub:tenant:{tenant_id}"


class UiEvent(BaseModel):
    type: str  # e.g. workflow.updated, approval.created
    tenant_id: UUID
    data: dict[str, Any] = Field(default_factory=dict)
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))


async def publish(redis: Redis, event: UiEvent) -> int:
    return int(await redis.publish(tenant_channel(event.tenant_id), event.model_dump_json()))
