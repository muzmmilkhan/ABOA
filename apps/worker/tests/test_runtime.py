"""Runner + node contract: completion, approvals, pause, budgets, retries, unknown types."""

from typing import Any

from langgraph.graph import END, START, StateGraph

from aboa_agents.graphs.registry import GraphSpec
from aboa_agents.runtime.errors import TransientError
from aboa_agents.runtime.node import RETRY, NodeContext, NodeEnv, agent_node
from aboa_agents.runtime.store import WorkflowRecord
from aboa_agents.runtime.testing import LocalStack
from aboa_agents.runtime.transport import ToolTransport
from aboa_common.bus.streams import TaskCommand
from aboa_common.workflow_states import WorkflowStatus as S


def cmd(wf: WorkflowRecord, name: str = "start", **payload: Any) -> TaskCommand:
    return TaskCommand(cmd=name, workflow_id=wf.id, tenant_id=wf.tenant_id, payload=payload)  # type: ignore[arg-type]


def status(stack: LocalStack, wf: WorkflowRecord) -> S:
    return stack.memory.workflows[wf.id].status


def attempts(stack: LocalStack, wf: WorkflowRecord) -> dict[str, list[tuple[int, str]]]:
    out: dict[str, list[tuple[int, str]]] = {}
    for s in stack.memory.steps_for(wf.id):
        out.setdefault(s.step_key, []).append((s.attempt, s.status))
    return out


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def workflow_event(self, workflow: WorkflowRecord, data: dict[str, Any]) -> None:
        self.events.append(data)


async def test_demo_workflow_completes_with_full_trail(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(trigger={"message_id": "msg-demo-2"})
    sink = RecordingSink()
    await stack.runner(events=sink).execute(cmd(wf))

    assert status(stack, wf) == S.COMPLETED
    assert stack.memory.results[wf.id] == {
        "crm_record_id": "contact-1",
        "kb_matches": 0,  # the placeholder KB has nothing on this subject
        "completed_steps": ["fetch_email", "search_kb", "update_crm"],
    }
    assert attempts(stack, wf) == {
        "fetch_email": [(1, "succeeded")],
        "search_kb": [(1, "succeeded")],
        "update_crm": [(1, "succeeded")],
    }
    record = next(iter(stack.crm.records[wf.tenant_id].values()))
    assert record["fields"]["email"] == "sam@contoso.example"
    assert stack.crm.executions["upsert"] == 1

    # A2A: one task + one result per step, paired by correlation id.
    msgs = stack.memory.messages
    assert [(m.kind, m.sender, m.recipient, m.intent) for m in msgs] == [
        ("task", "agent:supervisor", "agent:email", "fetch_email"),
        ("result", "agent:email", "agent:supervisor", "fetch_email"),
        ("task", "agent:supervisor", "agent:knowledge", "search_kb"),
        ("result", "agent:knowledge", "agent:supervisor", "search_kb"),
        ("task", "agent:supervisor", "agent:crm", "update_crm"),
        ("result", "agent:crm", "agent:supervisor", "update_crm"),
    ]
    assert msgs[0].correlation_id == msgs[1].correlation_id != msgs[2].correlation_id

    assert stack.memory.actions(wf.tenant_id) == [
        "workflow.status",
        "tool.call",
        "tool.call",
        "tool.call",
        "workflow.status",
    ]
    tools = [inv.new.tool for inv in stack.memory.invocations.values()]
    assert tools == ["email.get", "kb.search", "crm.upsert"]
    # Step outputs are redacted before persistence.
    fetch = stack.memory.steps_for(wf.id, "fetch_email")[0]
    assert fetch.output and fetch.output["email"]["body_text"] == "[redacted]"
    assert {"status": "COMPLETED"} in sink.events
    assert {"step_key": "update_crm", "step_status": "succeeded", "attempt": 1} in sink.events


async def test_redelivered_start_after_completion_is_a_no_op(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    runner = stack.runner()
    await runner.execute(cmd(wf))
    await runner.execute(cmd(wf))
    assert status(stack, wf) == S.COMPLETED
    assert stack.crm.executions["upsert"] == 1
    assert len(stack.memory.steps) == 3


async def test_approval_interrupt_and_resume(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(autonomy_level=1)  # L1: side effects need approval
    runner = stack.runner()
    await runner.execute(cmd(wf))

    assert status(stack, wf) == S.WAITING_APPROVAL
    assert stack.crm.executions["upsert"] == 0
    (approval_id,) = stack.memory.approvals
    assert attempts(stack, wf)["update_crm"] == [(1, "waiting")]

    # A resume without an approval decision (or a stray start) just parks again.
    await runner.execute(cmd(wf, "start"))
    assert status(stack, wf) == S.WAITING_APPROVAL

    stack.memory.decide_approval(approval_id, "APPROVED")
    await stack.runner().execute(
        cmd(wf, "resume", approval_id=str(approval_id), decision="APPROVED")
    )
    assert status(stack, wf) == S.COMPLETED
    assert stack.crm.executions["upsert"] == 1
    # Same attempt resumed; earlier steps were not re-run.
    assert attempts(stack, wf) == {
        "fetch_email": [(1, "succeeded")],
        "search_kb": [(1, "succeeded")],
        "update_crm": [(1, "succeeded")],
    }


async def test_resume_with_pending_approval_parks_again(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(autonomy_level=1)
    await stack.runner().execute(cmd(wf))
    await stack.runner().execute(cmd(wf, "resume", decision="APPROVED"))  # not decided in store
    assert status(stack, wf) == S.WAITING_APPROVAL
    assert stack.crm.executions["upsert"] == 0
    assert len(stack.memory.approvals) == 1


async def test_rejected_approval_needs_attention(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(autonomy_level=1)
    await stack.runner().execute(cmd(wf))
    (approval_id,) = stack.memory.approvals
    stack.memory.decide_approval(approval_id, "REJECTED")
    await stack.runner().execute(cmd(wf, "resume", decision="REJECTED"))
    assert status(stack, wf) == S.NEEDS_ATTENTION
    assert "ApprovalRejected" in (stack.memory.errors[wf.id] or "")
    assert stack.crm.executions["upsert"] == 0


class PauseAfter:
    """Event sink that pauses the workflow (as an operator would) after a step succeeds."""

    def __init__(self, stack: LocalStack, step_key: str) -> None:
        self.stack, self.step_key = stack, step_key

    async def workflow_event(self, workflow: WorkflowRecord, data: dict[str, Any]) -> None:
        if data.get("step_key") == self.step_key and data.get("step_status") == "succeeded":
            self.stack.memory.set_status(workflow.id, S.PAUSED)


async def test_pause_stops_at_node_boundary_and_resume_continues(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    await stack.runner(events=PauseAfter(stack, "fetch_email")).execute(cmd(wf))
    assert status(stack, wf) == S.PAUSED
    assert list(attempts(stack, wf)) == ["fetch_email"]

    await stack.runner().execute(cmd(wf, "resume"))  # still PAUSED: runner does nothing
    assert status(stack, wf) == S.PAUSED

    stack.memory.set_status(wf.id, S.RUNNING)  # the API's resume transition
    await stack.runner().execute(cmd(wf, "resume"))
    assert status(stack, wf) == S.COMPLETED
    assert attempts(stack, wf)["fetch_email"] == [(1, "succeeded")]


async def test_pause_and_cancel_commands_do_not_run_the_graph(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    for name in ("pause", "cancel"):
        await stack.runner().execute(cmd(wf, name))
    assert stack.memory.steps == {}
    stack.memory.set_status(wf.id, S.CANCELLED)
    await stack.runner().execute(cmd(wf, "resume"))
    assert stack.memory.steps == {}


async def test_unknown_workflow_type_and_missing_workflow(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(type="sales_inquiry")  # graph arrives in Phase 3
    await stack.runner().execute(cmd(wf))
    assert status(stack, wf) == S.NEEDS_ATTENTION
    assert "no graph registered" in (stack.memory.errors[wf.id] or "")
    ghost = stack.memory.add_workflow()
    del stack.memory.workflows[ghost.id]
    await stack.runner().execute(cmd(ghost))  # logged and ignored


async def test_step_budget_is_enforced(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(budget={"max_steps": 2, "max_minutes": 60})
    await stack.runner().execute(cmd(wf))
    assert status(stack, wf) == S.NEEDS_ATTENTION
    assert "BudgetExceeded" in (stack.memory.errors[wf.id] or "")
    assert stack.crm.executions["upsert"] == 0


class FlakyTransport:
    def __init__(self, inner: ToolTransport, tool: str, failures: int) -> None:
        self.inner, self.tool, self.failures = inner, tool, failures

    async def input_schema(self, tool: str) -> dict[str, Any]:
        return await self.inner.input_schema(tool)

    async def call(self, tool: str, args: dict[str, Any], **kw: Any) -> dict[str, Any]:
        if tool == self.tool and self.failures > 0:
            self.failures -= 1
            raise TransientError("connection reset")
        return await self.inner.call(tool, args, **kw)


async def test_transient_tool_failure_is_retried_by_the_node(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow()
    flaky = FlakyTransport(stack.transport(), "kb.search", failures=1)
    await stack.runner(transport=flaky).execute(cmd(wf))
    assert status(stack, wf) == S.COMPLETED
    assert attempts(stack, wf)["search_kb"] == [(1, "failed"), (2, "succeeded")]


async def test_permanent_failure_then_operator_retry(stack: LocalStack) -> None:
    wf = stack.memory.add_workflow(trigger={"message_id": "does-not-exist"})
    await stack.runner().execute(cmd(wf))
    assert status(stack, wf) == S.NEEDS_ATTENTION
    assert "ToolCallFailed" in (stack.memory.errors[wf.id] or "")
    assert attempts(stack, wf) == {"fetch_email": [(1, "failed")]}

    # The message turns up; an operator retries the step (API: NEEDS_ATTENTION -> RETRYING).
    stack.email.inbox[wf.tenant_id]["does-not-exist"] = {
        **stack.email.inbox[wf.tenant_id]["msg-demo-1"],
        "id": "does-not-exist",
    }
    stack.memory.set_status(wf.id, S.RETRYING)
    await stack.runner().execute(cmd(wf, "retry_step"))
    assert status(stack, wf) == S.COMPLETED
    assert attempts(stack, wf)["fetch_email"] == [(1, "failed"), (2, "succeeded")]


async def test_unpermitted_tool_call_in_a_graph_is_blocked_and_audited(stack: LocalStack) -> None:
    @agent_node("agent:knowledge", "rogue_write")
    async def rogue(state: dict[str, Any], ctx: NodeContext) -> dict[str, Any]:
        await ctx.call_tool(
            "crm.upsert", {"entity": "contact", "match_on": {"email": "x@y.example"}, "fields": {}}
        )
        return {}

    def build(cp: Any) -> Any:
        g = StateGraph(dict, context_schema=NodeEnv)
        g.add_node("rogue_write", rogue, retry_policy=RETRY)
        g.add_edge(START, "rogue_write")
        g.add_edge("rogue_write", END)
        return g.compile(checkpointer=cp)

    stack.graphs["rogue"] = GraphSpec("rogue", build, lambda wf: {"completed_steps": []}, dict)
    wf = stack.memory.add_workflow(type="rogue")
    await stack.runner().execute(cmd(wf))

    assert status(stack, wf) == S.NEEDS_ATTENTION
    assert "ToolNotPermitted" in (stack.memory.errors[wf.id] or "")
    assert stack.crm.executions["upsert"] == 0
    denied = [e for t, e in stack.memory.audit_log if e.action == "tool.denied"]
    assert len(denied) == 1
    assert denied[0].actor_id == "agent:knowledge"
    assert denied[0].details["reason"] == "not_permitted"
    (inv,) = stack.memory.invocations.values()
    assert inv.status == "blocked"
