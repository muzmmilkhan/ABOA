"""Redis Streams consumer for workflow commands (LLD section 8).

* ``XREADGROUP`` new commands; every ``reclaim_interval`` also ``XAUTOCLAIM`` entries idle for
  longer than ``reclaim_idle_ms`` (their worker died), which is what makes a killed worker's
  workflow resume elsewhere.
* One runner per workflow: ``SET wf:{id}:lock NX PX``, renewed in the background. If the lock
  is lost, execution is cancelled (the next owner continues from the checkpoint). If the lock
  is busy, the entry stays pending and is retried after the idle timeout.
* ``XACK`` only after the runner returns, i.e. after the checkpoint is committed.
* Poison handling counts *failures* (not deliveries, which also grow while a lock is busy): after
  ``max_failures`` the command goes to ``stream:dlq`` and the workflow to NEEDS_ATTENTION.
"""

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field

from redis.asyncio import Redis

from aboa_agents.runtime.runner import WorkflowRunner
from aboa_agents.runtime.store import RUNNABLE, AuditEntry
from aboa_common.bus import streams
from aboa_common.bus.locks import WorkflowLock
from aboa_common.workflow_states import WorkflowStatus

log = logging.getLogger(__name__)

FAILURES_TTL_SECONDS = 24 * 3600


@dataclass
class Worker:
    redis: Redis
    runner: WorkflowRunner
    consumer: str
    group: str = streams.AGENT_WORKERS_GROUP
    stream: str = streams.WORKFLOW_TASKS
    lock_ttl_ms: int = 60_000
    reclaim_idle_ms: int = 120_000
    reclaim_interval_s: float = 30.0
    max_failures: int = 5
    concurrency: int = 4
    _last_reclaim: float = field(default=0.0, init=False)
    _stop: asyncio.Event = field(default_factory=asyncio.Event, init=False)

    async def setup(self) -> None:
        await streams.ensure_group(self.redis, self.stream, self.group)

    def stop(self) -> None:
        self._stop.set()

    async def poll(self, *, block_ms: int | None = 5000, force_reclaim: bool = False) -> int:
        """One iteration: reclaim (if due) + read, then handle the batch. Returns #handled."""
        messages: list[streams.StreamMessage] = []
        now = time.monotonic()
        if force_reclaim or now - self._last_reclaim >= self.reclaim_interval_s:
            self._last_reclaim = now
            messages += await streams.reclaim(
                self.redis,
                group=self.group,
                consumer=self.consumer,
                min_idle_ms=self.reclaim_idle_ms,
                stream=self.stream,
            )
        messages += await streams.read(
            self.redis,
            group=self.group,
            consumer=self.consumer,
            stream=self.stream,
            count=self.concurrency * 2,
            block_ms=None if messages else block_ms,
        )
        sem = asyncio.Semaphore(self.concurrency)

        async def guarded(m: streams.StreamMessage) -> None:
            async with sem:
                await self.handle(m)

        await asyncio.gather(*(guarded(m) for m in messages))
        return len(messages)

    async def run_forever(self) -> None:  # pragma: no cover - exercised by the compose stack
        await self.setup()
        log.info("worker started", extra={"consumer": self.consumer})
        while not self._stop.is_set():
            try:
                await self.poll()
            except Exception:
                log.exception("poll failed")
                await asyncio.sleep(1)
        log.info("worker stopped", extra={"consumer": self.consumer})

    async def handle(self, message: streams.StreamMessage) -> None:
        cmd = message.command
        lock = WorkflowLock(self.redis, cmd.workflow_id, ttl_ms=self.lock_ttl_ms)
        if not await lock.acquire():
            log.info(
                "workflow locked elsewhere; leaving pending",
                extra={"workflow_id": str(cmd.workflow_id)},
            )
            return
        execution = asyncio.create_task(self.runner.execute(cmd))
        renewer = asyncio.create_task(self._renew(lock, execution))
        try:
            await execution
        except asyncio.CancelledError:
            lost = (
                renewer.done()
                and not renewer.cancelled()
                and renewer.exception() is None
                and renewer.result()
            )
            if not lost:
                raise  # worker shutdown: leave the entry pending for another worker
            log.warning(
                "lock lost; execution cancelled", extra={"workflow_id": str(cmd.workflow_id)}
            )
            return  # not acked: the next lock owner continues from the checkpoint
        except Exception:
            log.exception("command failed", extra={"workflow_id": str(cmd.workflow_id)})
            await self._record_failure(message)
            return
        finally:
            renewer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await renewer
            await lock.release()
        await streams.ack(self.redis, message.message_id, group=self.group, stream=self.stream)

    async def _renew(self, lock: WorkflowLock, execution: "asyncio.Task[None]") -> bool:
        """Renew every ttl/3; returns True (after cancelling execution) if the lock was lost."""
        interval = self.lock_ttl_ms / 3000
        while not execution.done():
            await asyncio.sleep(interval)
            if not execution.done() and not await lock.renew():
                execution.cancel()
                return True
        return False

    async def _record_failure(self, message: streams.StreamMessage) -> None:
        key = f"msgfail:{self.stream}:{message.message_id}"
        failures = int(await self.redis.incr(key))
        await self.redis.expire(key, FAILURES_TTL_SECONDS)
        if failures < self.max_failures:
            return
        cmd = message.command
        await streams.dead_letter(
            self.redis,
            message,
            reason=f"failed {failures} times",
            group=self.group,
            stream=self.stream,
        )
        await self.runner.store.transition(
            cmd.tenant_id,
            cmd.workflow_id,
            to=WorkflowStatus.NEEDS_ATTENTION,
            allowed_from=RUNNABLE,
            error=f"command {cmd.cmd} dead-lettered after {failures} failures",
            audit=AuditEntry(
                actor_type="system",
                actor_id="agent-runtime",
                action="workflow.dead_lettered",
                resource_type="workflow",
                resource_id=str(cmd.workflow_id),
                details={"cmd": cmd.cmd, "message_id": message.message_id},
            ),
        )
