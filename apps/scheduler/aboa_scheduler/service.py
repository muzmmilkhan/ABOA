"""Scheduler: durable timers + stalled-workflow sweep (LLD section 8).

Exactly one replica is active, chosen by a renewable Redis lease (``scheduler:leader``). The
leader, every tick:

* fires due timers: ``ZRANGEBYSCORE timers -inf now LIMIT 100`` -> ``XADD`` a ``resume``
  command -> mark the Postgres row ``fired`` -> ``ZREM``. The order makes delivery
  at-least-once: a crash between steps can repeat a resume, never lose one (the runner ignores a
  resume for a workflow that is not waiting).
* periodically rebuilds the Redis index from Postgres (covers lost index writes and Redis
  data loss),
* periodically re-enqueues workflows that are runnable but have made no progress for a while
  (e.g. the API committed a start but its enqueue failed, ADR-003).
"""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from redis.asyncio import Redis

from aboa_common import timers
from aboa_common.bus import streams
from aboa_common.bus.locks import RedisLease
from aboa_common.workflow_states import WorkflowStatus

log = logging.getLogger(__name__)

LEADER_KEY = "scheduler:leader"


@dataclass(frozen=True)
class StalledWorkflow:
    workflow_id: UUID
    tenant_id: UUID
    status: WorkflowStatus


class TimerRepository(Protocol):
    async def scheduled(self) -> list[timers.TimerRef]: ...
    async def mark_fired(self, timer: timers.TimerRef) -> bool: ...
    async def stalled_workflows(self, idle_seconds: int) -> list[StalledWorkflow]: ...


@dataclass
class Scheduler:
    redis: Redis
    repo: TimerRepository
    lease_ms: int = 10_000
    batch: int = 100
    rebuild_interval_s: float = 300.0
    sweep_interval_s: float = 60.0
    stall_after_s: int = 600
    clock: Callable[[], float] = time.time
    lease: RedisLease = field(init=False)
    is_leader: bool = field(default=False, init=False)
    _last_rebuild: float = field(default=float("-inf"), init=False)
    _last_sweep: float = field(default=float("-inf"), init=False)
    _stop: asyncio.Event = field(default_factory=asyncio.Event, init=False)

    def __post_init__(self) -> None:
        self.lease = RedisLease(self.redis, LEADER_KEY, self.lease_ms)

    def stop(self) -> None:
        self._stop.set()

    async def _hold_leadership(self) -> bool:
        if self.is_leader:
            self.is_leader = await self.lease.renew()
            if not self.is_leader:
                log.warning("lost scheduler leadership")
        else:
            self.is_leader = await self.lease.acquire()
            if self.is_leader:
                log.info("acquired scheduler leadership")
                self._last_rebuild = float("-inf")  # rebuild immediately on takeover
        return self.is_leader

    async def tick(self) -> dict[str, int]:
        stats = {"fired": 0, "rebuilt": 0, "requeued": 0}
        if not await self._hold_leadership():
            return stats
        now = time.monotonic()
        if now - self._last_rebuild >= self.rebuild_interval_s:
            self._last_rebuild = now
            stats["rebuilt"] = await self.rebuild()
        if now - self._last_sweep >= self.sweep_interval_s:
            self._last_sweep = now
            stats["requeued"] = await self.sweep_stalled()
        stats["fired"] = await self.fire_due()
        return stats

    async def rebuild(self) -> int:
        scheduled = await self.repo.scheduled()
        await timers.index(self.redis, *scheduled)
        return len(scheduled)

    async def fire_due(self) -> int:
        due = await self.redis.zrangebyscore(
            timers.TIMERS_ZSET, "-inf", self.clock(), start=0, num=self.batch
        )
        fired = 0
        for member in due:
            timer_id = member.decode() if isinstance(member, bytes) else str(member)
            raw = await self.redis.hget(timers.TIMERS_DATA, timer_id)
            if raw is None:  # index entry without data: drop it; rebuild restores real timers
                await timers.unindex(self.redis, timer_id)
                continue
            timer = timers.TimerRef.from_json(raw)
            await streams.enqueue(
                self.redis,
                streams.TaskCommand(
                    cmd="resume",
                    workflow_id=timer.workflow_id,
                    tenant_id=timer.tenant_id,
                    payload={
                        "source": "timer",
                        "timer_id": str(timer.id),
                        "kind": timer.kind,
                        **timer.payload,
                    },
                ),
            )
            await self.repo.mark_fired(timer)
            await timers.unindex(self.redis, timer_id)
            fired += 1
        return fired

    async def sweep_stalled(self) -> int:
        stalled = await self.repo.stalled_workflows(self.stall_after_s)
        for wf in stalled:
            cmd = "start" if wf.status == WorkflowStatus.PENDING else "resume"
            await streams.enqueue(
                self.redis,
                streams.TaskCommand(cmd=cmd, workflow_id=wf.workflow_id, tenant_id=wf.tenant_id),
            )
        if stalled:
            log.info("re-enqueued stalled workflows", extra={"count": len(stalled)})
        return len(stalled)

    async def run_forever(self, interval_s: float = 1.0) -> None:  # pragma: no cover
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval_s)
            except TimeoutError:
                pass
        if self.is_leader:
            await self.lease.release()


@dataclass
class MemoryTimerRepository:
    entries: dict[UUID, timers.TimerRef] = field(default_factory=dict)
    fired: list[UUID] = field(default_factory=list)
    stalled: list[StalledWorkflow] = field(default_factory=list)

    async def scheduled(self) -> list[timers.TimerRef]:
        return [t for t in self.entries.values() if t.id not in self.fired]

    async def mark_fired(self, timer: timers.TimerRef) -> bool:
        if timer.id in self.fired:
            return False
        self.fired.append(timer.id)
        return True

    async def stalled_workflows(self, idle_seconds: int) -> list[StalledWorkflow]:
        return list(self.stalled)
