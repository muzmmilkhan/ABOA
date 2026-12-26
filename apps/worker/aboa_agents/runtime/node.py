"""``@agent_node``: the contract every graph node runs under (LLD section 4.3).

Per execution of a node:

1. Halt check: if an operator paused or cancelled the workflow, stop at this boundary.
2. Budget check: step count and wall clock against the workflow budget.
3. A2A ``task`` envelope (supervisor -> agent) persisted to ``agent_messages``.
4. ``workflow_steps`` row: a new attempt, or the same attempt when resuming from ``waiting``.
5. The agent logic runs inside an ``agent.node`` span with a :class:`NodeContext`, whose
   ``call_tool`` goes through the Tool Gateway. ``ApprovalRequired`` parks the step in
   ``waiting`` and raises a LangGraph interrupt; on resume the logic runs again and the gateway
   finds the approval (already-succeeded calls replay from their stored results).
6. Output recorded, ``result`` envelope persisted, ``workflow.updated`` published.

Transient errors are retried by the node's RetryPolicy (see :data:`RETRY`); anything else fails
the step and propagates to the runner.
"""

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy, interrupt
from opentelemetry import trace

from aboa_agents import a2a
from aboa_agents.runtime.errors import (
    ApprovalRequired,
    BudgetExceeded,
    TransientError,
    WorkflowHalted,
)
from aboa_agents.runtime.gateway import ToolCallContext, ToolGateway
from aboa_agents.runtime.redact import redact
from aboa_agents.runtime.store import HALTED, RuntimeStore, StepRecord, WorkflowRecord

log = logging.getLogger(__name__)
tracer = trace.get_tracer("aboa.agents.node")

SUPERVISOR = "agent:supervisor"
RETRY = RetryPolicy(
    max_attempts=3, initial_interval=0.5, backoff_factor=2.0, jitter=True, retry_on=TransientError
)


class EventSink(Protocol):
    async def workflow_event(self, workflow: WorkflowRecord, data: dict[str, Any]) -> None: ...


class NullSink:
    async def workflow_event(self, workflow: WorkflowRecord, data: dict[str, Any]) -> None:
        return None


@dataclass(frozen=True)
class NodeEnv:
    """Per-run services handed to nodes through LangGraph's runtime context (not checkpointed)."""

    workflow: WorkflowRecord
    store: RuntimeStore
    gateway: ToolGateway
    events: EventSink


@dataclass(frozen=True)
class NodeContext:
    env: NodeEnv
    agent_id: str
    step_key: str
    step: StepRecord
    trace_id: str | None

    @property
    def workflow(self) -> WorkflowRecord:
        return self.env.workflow

    async def call_tool(
        self, tool: str, args: dict[str, Any], *, facts: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = ToolCallContext(
            tenant_id=self.workflow.tenant_id,
            workflow_id=self.workflow.id,
            agent_id=self.agent_id,
            step_key=self.step_key,
            step_id=self.step.id,
            autonomy_level=self.workflow.autonomy_level,
            trace_id=self.trace_id,
        )
        return await self.env.gateway.call(ctx, tool, args, facts=facts)


NodeFn = Callable[[dict[str, Any], NodeContext], Awaitable[dict[str, Any]]]


class GraphNode(Protocol):
    """What LangGraph calls: ``runtime`` is injected by keyword (matches its node protocol)."""

    def __call__(self, state: Any, *, runtime: Runtime[NodeEnv]) -> Awaitable[dict[str, Any]]: ...


def _trace_id() -> str | None:
    span_ctx = trace.get_current_span().get_span_context()
    return format(span_ctx.trace_id, "032x") if span_ctx.is_valid else None


async def _check_budget(env: NodeEnv) -> None:
    wf = env.workflow
    usage = await env.store.record_usage(wf.tenant_id, wf.id, steps=1)
    max_steps = int(wf.budget.get("max_steps", 60))
    if int(usage.get("steps", 0)) > max_steps:
        raise BudgetExceeded(f"step budget exhausted ({max_steps})")
    max_minutes = int(wf.budget.get("max_minutes", 20160))
    if datetime.now(UTC) - wf.created_at > timedelta(minutes=max_minutes):
        raise BudgetExceeded(f"wall-clock budget exhausted ({max_minutes} min)")


def agent_node(agent_id: str, step_key: str) -> Callable[[NodeFn], GraphNode]:
    def deco(fn: NodeFn) -> GraphNode:
        async def wrapper(state: Any, *, runtime: Runtime[NodeEnv]) -> dict[str, Any]:
            env = runtime.context
            wf = env.workflow
            current = await env.store.get_workflow(wf.tenant_id, wf.id)
            if current is None or current.status in HALTED:
                raise WorkflowHalted(current.status.value if current else "deleted")
            await _check_budget(env)

            with tracer.start_as_current_span(
                "agent.node",
                attributes={"workflow_id": str(wf.id), "agent": agent_id, "step_key": step_key},
            ) as span:
                trace_id = _trace_id()
                envelope = a2a.task(
                    workflow_id=wf.id,
                    tenant_id=wf.tenant_id,
                    sender=SUPERVISOR,
                    recipient=agent_id,
                    intent=step_key,
                    payload={"completed_steps": list(state.get("completed_steps", []))},
                    trace_context={"trace_id": trace_id} if trace_id else {},
                )
                await env.store.append_message(envelope)
                step = await env.store.begin_step(
                    wf.tenant_id,
                    wf.id,
                    step_key=step_key,
                    agent_id=agent_id,
                    input=envelope.payload,
                )
                span.set_attribute("attempt", step.attempt)
                ctx = NodeContext(env, agent_id, step_key, step, trace_id)
                await env.events.workflow_event(
                    wf, {"step_key": step_key, "step_status": "running", "attempt": step.attempt}
                )
                while True:
                    try:
                        update = await fn(state, ctx)
                        break
                    except ApprovalRequired as exc:
                        await env.store.finish_step(wf.tenant_id, step.id, status="waiting")
                        await env.events.workflow_event(
                            wf,
                            {
                                "step_key": step_key,
                                "step_status": "waiting",
                                "approval_id": str(exc.approval_id),
                            },
                        )
                        # First pass: raises GraphInterrupt (graph parks). On resume: returns the
                        # resume payload, and the loop re-runs the logic.
                        interrupt(
                            {
                                "type": "approval",
                                "approval_id": str(exc.approval_id),
                                "tool": exc.tool,
                                "reasons": exc.reasons,
                            }
                        )
                    except Exception as exc:
                        await env.store.finish_step(
                            wf.tenant_id,
                            step.id,
                            status="failed",
                            error=f"{type(exc).__name__}: {exc}"[:2000],
                        )
                        await env.events.workflow_event(
                            wf,
                            {
                                "step_key": step_key,
                                "step_status": "failed",
                                "attempt": step.attempt,
                            },
                        )
                        raise

                output = redact(update)
                await env.store.finish_step(
                    wf.tenant_id, step.id, status="succeeded", output=output
                )
                await env.store.append_message(
                    envelope.reply("result", {"output_keys": sorted(update)})
                )
                await env.events.workflow_event(
                    wf, {"step_key": step_key, "step_status": "succeeded", "attempt": step.attempt}
                )
                return {**update, "completed_steps": [step_key]}

            # Copy name/doc but never __wrapped__ (functools.wraps sets it): LangGraph inspects
            # the signature to inject ``runtime``, so it must see the wrapper's (state, runtime).

        for attr in ("__module__", "__name__", "__qualname__", "__doc__"):
            setattr(wrapper, attr, getattr(fn, attr))

        return wrapper

    return deco
