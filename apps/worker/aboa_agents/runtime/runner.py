"""Executes one workflow command against its LangGraph graph (LLD section 8).

The checkpoint (``thread_id = workflow.thread_id``) is the source of truth for progress, so
executing the same command twice, or a stale command, is safe: the graph continues from its
last committed super-step. Status changes are compare-and-set, so an operator's pause or cancel
always wins over the runtime.
"""

import logging
from dataclasses import dataclass, field
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from aboa_agents.graphs.registry import DEFAULT_GRAPHS, CompiledGraph, GraphSpec
from aboa_agents.runtime.errors import WorkflowHalted
from aboa_agents.runtime.gateway import ToolGateway
from aboa_agents.runtime.node import EventSink, NodeEnv, NullSink
from aboa_agents.runtime.store import RUNNABLE, AuditEntry, RuntimeStore, WorkflowRecord
from aboa_common.bus.streams import TaskCommand
from aboa_common.workflow_states import TERMINAL, WorkflowStatus

log = logging.getLogger(__name__)

RUNTIME_ACTOR = "agent-runtime"
_RUNNING = frozenset({WorkflowStatus.RUNNING})


@dataclass
class WorkflowRunner:
    store: RuntimeStore
    gateway: ToolGateway
    checkpointer: BaseCheckpointSaver[Any]
    events: EventSink = field(default_factory=NullSink)
    graphs: dict[str, GraphSpec] = field(default_factory=lambda: dict(DEFAULT_GRAPHS))
    _compiled: dict[str, CompiledGraph] = field(default_factory=dict)

    def graph(self, spec: GraphSpec) -> CompiledGraph:
        if spec.type not in self._compiled:
            self._compiled[spec.type] = spec.build(self.checkpointer)
        return self._compiled[spec.type]

    async def _transition(
        self,
        wf: WorkflowRecord,
        to: WorkflowStatus,
        allowed_from: frozenset[WorkflowStatus],
        *,
        error: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> bool:
        ok = await self.store.transition(
            wf.tenant_id,
            wf.id,
            to=to,
            allowed_from=allowed_from,
            error=error,
            result=result,
            audit=AuditEntry(
                actor_type="system",
                actor_id=RUNTIME_ACTOR,
                action="workflow.status",
                resource_type="workflow",
                resource_id=str(wf.id),
                details={"to": to.value, **({"error": error} if error else {})},
            ),
        )
        if ok:
            await self.events.workflow_event(wf, {"status": to.value})
        return ok

    async def execute(self, command: TaskCommand) -> None:
        wf = await self.store.get_workflow(command.tenant_id, command.workflow_id)
        if wf is None:
            log.warning(
                "command for unknown workflow", extra={"workflow_id": str(command.workflow_id)}
            )
            return
        if command.cmd in ("pause", "cancel"):
            # The API already changed the status; a running node stops at its next boundary.
            return
        if wf.status in TERMINAL or wf.status not in RUNNABLE:
            log.info(
                "workflow not runnable",
                extra={"workflow_id": str(wf.id), "status": wf.status.value},
            )
            return
        spec = self.graphs.get(wf.type)
        if spec is None:
            await self._transition(
                wf,
                WorkflowStatus.NEEDS_ATTENTION,
                RUNNABLE,
                error=f"no graph registered for workflow type {wf.type!r}",
            )
            return

        graph = self.graph(spec)
        config: Any = {"configurable": {"thread_id": wf.thread_id}}
        snapshot = await graph.aget_state(config)
        graph_input: Any
        if snapshot.created_at is None:
            graph_input = spec.initial_state(wf)
        elif snapshot.interrupts:
            if command.cmd != "resume" or not command.payload:
                # Parked on an approval/event: nothing to do until a resume with a payload.
                await self._transition(wf, WorkflowStatus.WAITING_APPROVAL, RUNNABLE)
                return
            graph_input = Command(resume=command.payload)
        elif not snapshot.next:
            await self._transition(
                wf, WorkflowStatus.COMPLETED, RUNNABLE, result=spec.summarize(dict(snapshot.values))
            )
            return
        else:
            graph_input = None  # continue from the last checkpoint (crash recovery, retry)

        if not await self._transition(wf, WorkflowStatus.RUNNING, RUNNABLE):
            return
        env = NodeEnv(workflow=wf, store=self.store, gateway=self.gateway, events=self.events)
        try:
            await graph.ainvoke(graph_input, config, context=env)
        except WorkflowHalted as halted:
            log.info("workflow halted", extra={"workflow_id": str(wf.id), "status": halted.status})
            return
        except Exception as exc:
            log.exception("workflow step failed", extra={"workflow_id": str(wf.id)})
            await self._transition(
                wf,
                WorkflowStatus.NEEDS_ATTENTION,
                _RUNNING,
                error=f"{type(exc).__name__}: {exc}"[:2000],
            )
            return

        snapshot = await graph.aget_state(config)
        if snapshot.interrupts:
            await self._transition(wf, WorkflowStatus.WAITING_APPROVAL, _RUNNING)
        elif not snapshot.next:
            await self._transition(
                wf, WorkflowStatus.COMPLETED, _RUNNING, result=spec.summarize(dict(snapshot.values))
            )
