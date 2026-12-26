import uuid
from datetime import UTC, datetime, timedelta

import fakeredis

from aboa_common import timers
from aboa_common.bus import streams
from aboa_common.workflow_states import WorkflowStatus
from aboa_scheduler.service import MemoryTimerRepository, Scheduler, StalledWorkflow

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def timer(minutes: int, **payload: object) -> timers.TimerRef:
    return timers.TimerRef(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        workflow_id=uuid.uuid4(),
        kind="followup",
        due_at=NOW + timedelta(minutes=minutes),
        payload=dict(payload),
    )


def make(repo: MemoryTimerRepository, redis: fakeredis.FakeAsyncRedis | None = None) -> Scheduler:
    return Scheduler(redis or fakeredis.FakeAsyncRedis(), repo, clock=lambda: NOW.timestamp())


async def commands(redis: fakeredis.FakeAsyncRedis) -> list[streams.TaskCommand]:
    entries = await redis.xrange(streams.WORKFLOW_TASKS)
    return [streams.TaskCommand.model_validate_json(f[b"data"]) for _, f in entries]


async def test_leader_rebuilds_index_and_fires_only_due_timers() -> None:
    due, later = timer(-5, touch=2), timer(30)
    repo = MemoryTimerRepository({due.id: due, later.id: later})
    s = make(repo)
    stats = await s.tick()
    assert stats == {"fired": 1, "rebuilt": 2, "requeued": 0}
    (cmd,) = await commands(s.redis)  # type: ignore[arg-type]
    assert (cmd.cmd, cmd.workflow_id, cmd.tenant_id) == ("resume", due.workflow_id, due.tenant_id)
    assert cmd.payload == {
        "source": "timer",
        "timer_id": str(due.id),
        "kind": "followup",
        "touch": 2,
    }
    assert repo.fired == [due.id]
    assert await s.redis.zrange(timers.TIMERS_ZSET, 0, -1) == [str(later.id).encode()]
    assert await s.redis.hget(timers.TIMERS_DATA, str(due.id)) is None
    assert (await s.tick())["fired"] == 0  # nothing new


async def test_only_one_leader() -> None:
    redis = fakeredis.FakeAsyncRedis()
    t = timer(-1)
    repo = MemoryTimerRepository({t.id: t})
    a, b = make(repo, redis), make(repo, redis)
    await a.tick()
    assert a.is_leader
    assert (await b.tick()) == {"fired": 0, "rebuilt": 0, "requeued": 0}
    assert not b.is_leader
    await a.lease.release()  # leader shuts down -> follower takes over
    assert (await b.tick())["rebuilt"] == 0  # already fired timers are not rebuilt
    assert b.is_leader


async def test_lost_leadership_is_detected() -> None:
    s = make(MemoryTimerRepository())
    await s.tick()
    await s.redis.set("scheduler:leader", "someone-else")
    await s.tick()
    assert not s.is_leader


async def test_orphan_index_entries_are_dropped() -> None:
    s = make(MemoryTimerRepository())
    await s.redis.zadd(timers.TIMERS_ZSET, {"orphan": 0})
    assert await s.fire_due() == 0
    assert await s.redis.zcard(timers.TIMERS_ZSET) == 0


async def test_stalled_workflows_are_requeued() -> None:
    pending, running = uuid.uuid4(), uuid.uuid4()
    tenant = uuid.uuid4()
    repo = MemoryTimerRepository(
        stalled=[
            StalledWorkflow(pending, tenant, WorkflowStatus.PENDING),
            StalledWorkflow(running, tenant, WorkflowStatus.RUNNING),
        ]
    )
    s = make(repo)
    assert (await s.tick())["requeued"] == 2
    cmds = {c.workflow_id: c.cmd for c in await commands(s.redis)}  # type: ignore[arg-type]
    assert cmds == {pending: "start", running: "resume"}
    assert (await s.tick())["requeued"] == 0  # sweep interval not yet elapsed


async def test_timer_json_round_trip_and_unindex() -> None:
    t = timer(1, a=1)
    assert timers.TimerRef.from_json(t.to_json()) == t
    redis = fakeredis.FakeAsyncRedis()
    await timers.index(redis)  # no-op
    await timers.index(redis, t)
    await timers.unindex(redis, t.id)
    assert await redis.zcard(timers.TIMERS_ZSET) == 0
