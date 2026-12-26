"""Chaos test (Phase 2 exit gate, LLD section 15): kill a worker mid-step and prove that

* another worker reclaims the un-acked command and resumes from the last checkpoint,
* completed steps are not re-executed,
* the side effect (``crm.upsert``) reaches the provider exactly once.

"Kill" is a ``BaseException`` raised at the chosen point: like a SIGKILL, it bypasses every
``except Exception`` handler, so the step row stays ``running``, the stream entry stays un-acked
and no checkpoint is written for the interrupted super-step. The dead worker's lock is then
re-planted (a killed process never releases it) so the new worker must wait for it to expire.
"""

from typing import Any

import pytest

from aboa_agents.runtime.store import WorkflowRecord
from aboa_agents.runtime.testing import LocalStack
from aboa_agents.runtime.transport import ToolTransport
from aboa_common.bus import streams
from aboa_common.workflow_states import WorkflowStatus as S


class WorkerKilled(BaseException):
    """Simulated process death."""


class KillAfterToolReturns:
    """Dies after the MCP call returned but before the gateway recorded the outcome."""

    def __init__(self, inner: ToolTransport, tool: str) -> None:
        self.inner, self.tool, self.armed = inner, tool, True

    async def input_schema(self, tool: str) -> dict[str, Any]:
        return await self.inner.input_schema(tool)

    async def call(self, tool: str, args: dict[str, Any], **kw: Any) -> dict[str, Any]:
        result = await self.inner.call(tool, args, **kw)
        if tool == self.tool and self.armed:
            self.armed = False
            raise WorkerKilled
        return result


class KillOnStepEvent:
    """Dies when a step reaches a status: ``succeeded`` = after the node's work and its step
    record, before LangGraph commits the checkpoint; ``running`` = before the node's work."""

    def __init__(self, step_key: str, step_status: str) -> None:
        self.step_key, self.step_status, self.armed = step_key, step_status, True

    async def workflow_event(self, workflow: WorkflowRecord, data: dict[str, Any]) -> None:
        if (
            self.armed
            and data.get("step_key") == self.step_key
            and data.get("step_status") == self.step_status
        ):
            self.armed = False
            raise WorkerKilled


async def pending_count(stack: LocalStack) -> int:
    info = await stack.redis.xpending(streams.WORKFLOW_TASKS, streams.AGENT_WORKERS_GROUP)
    return int(info["pending"])


@pytest.mark.parametrize(
    ("kill_point", "expected_update_attempts", "invocation_status_after_kill"),
    [
        ("before_side_effect", [(1, "running"), (2, "succeeded")], None),
        ("after_tool_returned", [(1, "running"), (2, "succeeded")], "pending"),
        ("before_checkpoint", [(1, "succeeded"), (2, "succeeded")], "succeeded"),
    ],
)
async def test_worker_killed_mid_step_resumes_without_duplicate_side_effects(
    stack: LocalStack,
    kill_point: str,
    expected_update_attempts: list[tuple[int, str]],
    invocation_status_after_kill: str | None,
) -> None:
    wf = stack.memory.add_workflow(trigger={"message_id": "msg-demo-1"})
    await streams.enqueue(
        stack.redis, streams.TaskCommand(cmd="start", workflow_id=wf.id, tenant_id=wf.tenant_id)
    )

    if kill_point == "after_tool_returned":
        doomed_runner = stack.runner(
            transport=KillAfterToolReturns(stack.transport(), "crm.upsert")
        )
    elif kill_point == "before_checkpoint":
        doomed_runner = stack.runner(events=KillOnStepEvent("update_crm", "succeeded"))
    else:
        doomed_runner = stack.runner(events=KillOnStepEvent("update_crm", "running"))
    doomed = stack.worker("worker-a", doomed_runner, lock_ttl_ms=300, reclaim_idle_ms=0)
    await doomed.setup()

    with pytest.raises(WorkerKilled):
        await doomed.poll(block_ms=None)

    # State right after the kill.
    assert stack.memory.workflows[wf.id].status == S.RUNNING
    assert await pending_count(stack) == 1  # never acked
    upserts = [i for i in stack.memory.invocations.values() if i.new.tool == "crm.upsert"]
    if invocation_status_after_kill is None:
        assert upserts == []
        assert stack.crm.executions["upsert"] == 0
    else:
        assert [i.status for i in upserts] == [invocation_status_after_kill]
        assert stack.crm.executions["upsert"] == 1
    # A killed process never releases its lock: re-plant it with the remaining TTL.
    await stack.redis.set(f"wf:{wf.id}:lock", "dead-worker-token", px=200)

    survivor = stack.worker("worker-b", stack.runner(), lock_ttl_ms=300, reclaim_idle_ms=0)
    assert await survivor.poll(block_ms=None, force_reclaim=True) == 1  # reclaimed, lock busy
    assert stack.memory.workflows[wf.id].status == S.RUNNING
    assert await pending_count(stack) == 1

    import asyncio

    await asyncio.sleep(0.25)  # dead worker's lock expires
    assert await survivor.poll(block_ms=None, force_reclaim=True) == 1

    assert stack.memory.workflows[wf.id].status == S.COMPLETED
    assert await pending_count(stack) == 0
    assert stack.crm.executions["upsert"] == 1  # exactly once at the provider
    assert len(stack.crm.records[wf.tenant_id]) == 1
    upserts = [i for i in stack.memory.invocations.values() if i.new.tool == "crm.upsert"]
    assert [i.status for i in upserts] == ["succeeded"]
    # Steps checkpointed before the kill were not re-executed.
    steps = {s.step_key: [] for s in stack.memory.steps_for(wf.id)}  # type: dict[str, list[tuple[int, str]]]
    for s in stack.memory.steps_for(wf.id):
        steps[s.step_key].append((s.attempt, s.status))
    assert steps["fetch_email"] == [(1, "succeeded")]
    assert steps["search_kb"] == [(1, "succeeded")]
    assert steps["update_crm"] == expected_update_attempts
    assert stack.memory.results[wf.id]["crm_record_id"] == "contact-1"
