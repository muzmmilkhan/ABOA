"""Redis Streams work distribution with consumer groups (ADR-003, LLD section 8).

Delivery is at-least-once: consumers ack only after their checkpoint commits, and stuck entries
are reclaimed with XAUTOCLAIM after a visibility timeout.
"""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import ResponseError

WORKFLOW_TASKS = "stream:workflow.tasks"
EVENTS_INBOUND = "stream:events.inbound"
DEAD_LETTER = "stream:dlq"
AGENT_WORKERS_GROUP = "agent-workers"
STREAM_MAXLEN = 1_000_000

Command = Literal["start", "resume", "pause", "cancel", "retry_step"]


class TaskCommand(BaseModel):
    cmd: Command
    workflow_id: UUID
    tenant_id: UUID
    payload: dict[str, Any] = Field(default_factory=dict)


class StreamMessage(BaseModel):
    message_id: str
    command: TaskCommand
    deliveries: int = 1


async def enqueue(redis: Redis, command: TaskCommand, stream: str = WORKFLOW_TASKS) -> str:
    msg_id = await redis.xadd(
        stream, {"data": command.model_dump_json()}, maxlen=STREAM_MAXLEN, approximate=True
    )
    return msg_id.decode() if isinstance(msg_id, bytes) else str(msg_id)


async def ensure_group(redis: Redis, stream: str, group: str) -> None:
    try:
        await redis.xgroup_create(stream, group, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _decode(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _parse(entries: list[Any]) -> list[StreamMessage]:
    out = []
    for msg_id, fields in entries:
        if not fields:  # entry was trimmed or deleted
            continue
        data = fields.get(b"data", fields.get("data"))
        out.append(
            StreamMessage(
                message_id=_decode(msg_id), command=TaskCommand.model_validate_json(_decode(data))
            )
        )
    return out


async def read(
    redis: Redis,
    *,
    group: str,
    consumer: str,
    stream: str = WORKFLOW_TASKS,
    count: int = 10,
    block_ms: int | None = 5000,
) -> list[StreamMessage]:
    resp: Any = await redis.xreadgroup(group, consumer, {stream: ">"}, count=count, block=block_ms)
    if not resp:
        return []
    # RESP2 returns [[stream, entries]]; RESP3 returns {stream: [entries]}.
    entries = next(iter(resp.values()))[0] if isinstance(resp, dict) else resp[0][1]
    return _parse(entries)


async def ack(redis: Redis, *message_ids: str, group: str, stream: str = WORKFLOW_TASKS) -> int:
    return int(await redis.xack(stream, group, *message_ids))


async def reclaim(
    redis: Redis,
    *,
    group: str,
    consumer: str,
    min_idle_ms: int,
    stream: str = WORKFLOW_TASKS,
    count: int = 50,
) -> list[StreamMessage]:
    """Claim entries idle longer than ``min_idle_ms`` (e.g. their consumer crashed)."""
    resp: Any = await redis.xautoclaim(stream, group, consumer, min_idle_ms, "0-0", count=count)
    messages = _parse(resp[1])
    if messages:
        pending = await redis.xpending_range(
            stream, group, min=messages[0].message_id, max=messages[-1].message_id, count=count
        )
        times = {_decode(p["message_id"]): int(p["times_delivered"]) for p in pending}
        for m in messages:
            m.deliveries = times.get(m.message_id, 1)
    return messages


async def dead_letter(
    redis: Redis, message: StreamMessage, *, reason: str, group: str, stream: str = WORKFLOW_TASKS
) -> None:
    """Move a poison message to the DLQ and ack it on the source stream."""
    await redis.xadd(
        DEAD_LETTER,
        {"data": message.command.model_dump_json(), "source": stream, "reason": reason},
        maxlen=STREAM_MAXLEN,
        approximate=True,
    )
    await ack(redis, message.message_id, group=group, stream=stream)
