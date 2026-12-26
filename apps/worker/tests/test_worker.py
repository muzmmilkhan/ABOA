"""Stream consumer: ack after success, poison handling, lock loss, shutdown."""

import asyncio
import uuid

import pytest

from aboa_agents.runtime.runner import WorkflowRunner
from aboa_agents.runtime.testing import LocalStack
from aboa_common.bus import streams
from aboa_common.workflow_states import WorkflowStatus as S


async def pending(stack: LocalStack) -> int:
    info = await stack.redis.xpending(streams.WORKFLOW_TASKS, streams.AGENT_WORKERS_GROUP)
    return int(info["pending"])


async def enqueue(stack: LocalStack, wf_id: uuid.UUID, tenant: uuid.UUID) -> None:
    await streams.enqueue(
        stack.redis, streams.TaskCommand(cmd="start", workflow_id=wf_id, tenant_id=tenant)
    )


async def test_successful_command_is_acked_and_lock_released(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    await enqueue(stack, wf.id, wf.tenant_id)
    worker = stack.worker("w1")
    await worker.setup()
    assert await worker.poll(block_ms=None) == 1
    assert stack.memory.workflows[wf.id].status == S.COMPLETED
    assert await pending(stack) == 0
    assert await stack.redis.get(f"wf:{wf.id}:lock") is None
    assert await worker.poll(block_ms=None) == 0


class FailingRunner(WorkflowRunner):
    async def execute(self, command: streams.TaskCommand) -> None:
        raise RuntimeError("database unavailable")


async def test_repeated_failures_go_to_dead_letter_queue(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(status=S.RUNNING)
    await enqueue(stack, wf.id, wf.tenant_id)
    base = stack.runner()
    runner = FailingRunner(store=base.store, gateway=base.gateway, checkpointer=base.checkpointer)
    worker = stack.worker("w1", runner, reclaim_idle_ms=0, max_failures=3)
    await worker.setup()
    for _ in range(2):
        await worker.poll(block_ms=None, force_reclaim=True)
        assert await pending(stack) == 1
    await worker.poll(block_ms=None, force_reclaim=True)
    assert await pending(stack) == 0
    (dlq_entry,) = await stack.redis.xrange(streams.DEAD_LETTER)
    assert dlq_entry[1][b"reason"] == b"failed 3 times"
    assert stack.memory.workflows[wf.id].status == S.NEEDS_ATTENTION
    assert stack.memory.actions(wf.tenant_id) == ["workflow.dead_lettered"]


class SlowRunner(WorkflowRunner):
    started: asyncio.Event

    async def execute(self, command: streams.TaskCommand) -> None:
        self.started.set()
        await asyncio.sleep(10)


async def test_lost_lock_cancels_execution_and_leaves_entry_pending(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    await enqueue(stack, wf.id, wf.tenant_id)
    base = stack.runner()
    runner = SlowRunner(store=base.store, gateway=base.gateway, checkpointer=base.checkpointer)
    runner.started = asyncio.Event()
    worker = stack.worker("w1", runner, lock_ttl_ms=150)
    await worker.setup()
    task = asyncio.create_task(worker.poll(block_ms=None))
    await runner.started.wait()
    await stack.redis.set(f"wf:{wf.id}:lock", "someone-else")  # lock stolen after expiry
    await asyncio.wait_for(task, timeout=2)
    assert await pending(stack) == 1
    assert await stack.redis.get(f"wf:{wf.id}:lock") == b"someone-else"  # not deleted by us


async def test_shutdown_cancellation_leaves_entry_pending(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    await enqueue(stack, wf.id, wf.tenant_id)
    base = stack.runner()
    runner = SlowRunner(store=base.store, gateway=base.gateway, checkpointer=base.checkpointer)
    runner.started = asyncio.Event()
    worker = stack.worker("w1", runner)
    await worker.setup()
    task = asyncio.create_task(worker.poll(block_ms=None))
    await runner.started.wait()
    worker.stop()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await pending(stack) == 1
    assert await stack.redis.get(f"wf:{wf.id}:lock") is None


async def test_concurrent_commands_for_one_workflow_run_once(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    for _ in range(3):
        await enqueue(stack, wf.id, wf.tenant_id)
    worker = stack.worker("w1", reclaim_idle_ms=0)
    await worker.setup()
    await worker.poll(block_ms=None)
    # Duplicates either hit the busy lock (left pending) or found the workflow finished.
    for _ in range(3):
        await worker.poll(block_ms=None, force_reclaim=True)
    assert await pending(stack) == 0
    assert stack.memory.workflows[wf.id].status == S.COMPLETED
    assert stack.crm.executions["upsert"] == 1
    assert len(stack.memory.steps) == 3
