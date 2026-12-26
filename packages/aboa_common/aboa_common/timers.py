"""Durable timers (LLD section 8).

Postgres ``timers`` is the source of truth; the Redis sorted set ``timers`` (score = due epoch
seconds, member = timer id) plus the hash ``timers:data`` (id -> JSON) is the scheduler's fast
index. Scheduling writes the row in the caller's transaction; :func:`index` mirrors it into Redis
after commit. If that mirror write is lost, the scheduler's periodic rebuild restores it.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from aboa_common.db.models import Timer

TIMERS_ZSET = "timers"
TIMERS_DATA = "timers:data"


@dataclass(frozen=True)
class TimerRef:
    id: UUID
    tenant_id: UUID
    workflow_id: UUID
    kind: str
    due_at: datetime
    payload: dict[str, Any]

    def to_json(self) -> str:
        return json.dumps(
            {
                "id": str(self.id),
                "tenant_id": str(self.tenant_id),
                "workflow_id": str(self.workflow_id),
                "kind": self.kind,
                "due_at": self.due_at.isoformat(),
                "payload": self.payload,
            }
        )

    @classmethod
    def from_json(cls, raw: str | bytes) -> "TimerRef":
        d = json.loads(raw)
        return cls(
            id=UUID(d["id"]),
            tenant_id=UUID(d["tenant_id"]),
            workflow_id=UUID(d["workflow_id"]),
            kind=d["kind"],
            due_at=datetime.fromisoformat(d["due_at"]),
            payload=d.get("payload") or {},
        )


async def schedule(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    workflow_id: UUID,
    kind: str,
    due_at: datetime,
    payload: dict[str, Any] | None = None,
) -> TimerRef:
    """Insert the timer row in the caller's transaction; call :func:`index` after commit."""
    row = Timer(
        tenant_id=tenant_id,
        workflow_id=workflow_id,
        kind=kind,
        due_at=due_at,
        payload=payload or {},
    )
    session.add(row)
    await session.flush()
    return TimerRef(row.id, tenant_id, workflow_id, kind, due_at, dict(row.payload))


async def index(redis: Redis, *timers: TimerRef) -> None:
    if not timers:
        return
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zadd(TIMERS_ZSET, {str(t.id): t.due_at.timestamp() for t in timers})
        pipe.hset(TIMERS_DATA, mapping={str(t.id): t.to_json() for t in timers})
        await pipe.execute()


async def unindex(redis: Redis, timer_id: UUID | str) -> None:
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zrem(TIMERS_ZSET, str(timer_id))
        pipe.hdel(TIMERS_DATA, str(timer_id))
        await pipe.execute()


async def cancel(session: AsyncSession, redis: Redis, timer_id: UUID) -> bool:
    """Cancel a scheduled timer (commits the caller's session)."""
    changed = await session.scalar(
        update(Timer)
        .where(Timer.id == timer_id, Timer.status == "scheduled")
        .values(status="cancelled")
        .returning(Timer.id)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    await unindex(redis, timer_id)
    return changed is not None
