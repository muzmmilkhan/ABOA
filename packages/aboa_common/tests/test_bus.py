import asyncio
from uuid import uuid4

import fakeredis
import pytest

from aboa_common.bus import events, locks, streams

GROUP = streams.AGENT_WORKERS_GROUP


@pytest.fixture
def redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis()


def cmd(c: streams.Command = "start") -> streams.TaskCommand:
    return streams.TaskCommand(cmd=c, workflow_id=uuid4(), tenant_id=uuid4(), payload={"k": 1})


async def test_enqueue_read_ack(redis: fakeredis.FakeAsyncRedis) -> None:
    await streams.ensure_group(redis, streams.WORKFLOW_TASKS, GROUP)
    await streams.ensure_group(redis, streams.WORKFLOW_TASKS, GROUP)  # idempotent
    sent = cmd()
    await streams.enqueue(redis, sent)
    got = await streams.read(redis, group=GROUP, consumer="w1", block_ms=None)
    assert [m.command for m in got] == [sent]
    assert await streams.ack(redis, got[0].message_id, group=GROUP) == 1
    assert await streams.read(redis, group=GROUP, consumer="w1", block_ms=None) == []


async def test_reclaim_after_consumer_crash_and_dead_letter(
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    await streams.ensure_group(redis, streams.WORKFLOW_TASKS, GROUP)
    sent = cmd("resume")
    await streams.enqueue(redis, sent)
    await streams.read(redis, group=GROUP, consumer="crashed", block_ms=None)  # never acked
    await asyncio.sleep(0.02)
    claimed = await streams.reclaim(redis, group=GROUP, consumer="w2", min_idle_ms=10)
    assert [m.command for m in claimed] == [sent]
    assert claimed[0].deliveries == 2

    await streams.dead_letter(redis, claimed[0], reason="poison", group=GROUP)
    assert await redis.xlen(streams.DEAD_LETTER) == 1
    pending = await redis.xpending(streams.WORKFLOW_TASKS, GROUP)
    assert pending["pending"] == 0


async def test_workflow_lock_is_exclusive_and_owner_checked(
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    wf = uuid4()
    a, b = locks.WorkflowLock(redis, wf, ttl_ms=1000), locks.WorkflowLock(redis, wf, ttl_ms=1000)
    assert await a.acquire()
    assert not await b.acquire()
    assert not await b.renew()
    assert not await b.release()  # b cannot delete a's lock
    assert await a.renew()
    assert await a.release()
    assert await b.acquire()


async def test_lock_expires(redis: fakeredis.FakeAsyncRedis) -> None:
    wf = uuid4()
    a = locks.WorkflowLock(redis, wf, ttl_ms=20)
    assert await a.acquire()
    await asyncio.sleep(0.05)
    assert await locks.WorkflowLock(redis, wf).acquire()
    assert not await a.release()


async def test_publish_tenant_event(redis: fakeredis.FakeAsyncRedis) -> None:
    tenant = uuid4()
    pubsub = redis.pubsub()
    await pubsub.subscribe(events.tenant_channel(tenant))
    await pubsub.get_message(timeout=0.1)  # subscribe confirmation
    await events.publish(redis, events.UiEvent(type="workflow.updated", tenant_id=tenant))
    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
    assert msg is not None
    assert events.UiEvent.model_validate_json(msg["data"]).type == "workflow.updated"
    await pubsub.aclose()
