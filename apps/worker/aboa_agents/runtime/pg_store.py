"""PostgreSQL implementation of :class:`RuntimeStore`.

Each method is one transaction in a tenant-scoped session (``app.tenant_id`` set, so Row-Level
Security applies). Audit entries are written in the same transaction as the change they record.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aboa_agents.a2a import AgentEnvelope
from aboa_agents.runtime.store import (
    APPROVAL_SLA,
    AuditEntry,
    InvocationRecord,
    InvocationStatus,
    NewApproval,
    NewInvocation,
    StepRecord,
    StepStatus,
    WorkflowRecord,
)
from aboa_common import audit as audit_log
from aboa_common.db.models import (
    AgentMessage,
    AgentPermission,
    Approval,
    ToolInvocation,
    Workflow,
    WorkflowStep,
)
from aboa_common.db.session import tenant_session
from aboa_common.workflow_states import TERMINAL, WorkflowStatus


async def _audit(session: AsyncSession, tenant_id: UUID, entry: AuditEntry) -> None:
    await audit_log.record(
        session,
        tenant_id=tenant_id,
        actor_type=entry.actor_type,
        actor_id=entry.actor_id,
        action=entry.action,
        resource_type=entry.resource_type,
        resource_id=entry.resource_id,
        details=entry.details,
        approval_id=entry.approval_id,
        trace_id=entry.trace_id,
    )


def _record(wf: Workflow) -> WorkflowRecord:
    return WorkflowRecord(
        id=wf.id,
        tenant_id=wf.tenant_id,
        type=wf.type,
        status=wf.status,
        autonomy_level=wf.autonomy_level,
        trigger=dict(wf.trigger or {}),
        thread_id=wf.thread_id,
        budget=dict(wf.budget or {}),
        usage=dict(wf.usage or {}),
        created_at=wf.created_at,
    )


class PostgresRuntimeStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    def _session(self, tenant_id: UUID) -> Any:
        return tenant_session(self.sessions, tenant_id)

    async def get_workflow(self, tenant_id: UUID, workflow_id: UUID) -> WorkflowRecord | None:
        async with self._session(tenant_id) as s:
            wf = await s.get(Workflow, workflow_id)
            return _record(wf) if wf else None

    async def transition(
        self,
        tenant_id: UUID,
        workflow_id: UUID,
        *,
        to: WorkflowStatus,
        allowed_from: frozenset[WorkflowStatus],
        error: str | None = None,
        result: dict[str, Any] | None = None,
        audit: AuditEntry | None = None,
    ) -> bool:
        values: dict[str, Any] = {"status": to, "error": error}
        if result is not None:
            values["result"] = result
        if to in TERMINAL:
            values["completed_at"] = func.now()
        async with self._session(tenant_id) as s, s.begin():
            changed = await s.scalar(
                update(Workflow)
                .where(Workflow.id == workflow_id, Workflow.status.in_(list(allowed_from)))
                .values(**values)
                .returning(Workflow.id)
                .execution_options(synchronize_session=False)
            )
            if changed is None:
                return False
            if audit:
                await _audit(s, tenant_id, audit)
            return True

    async def record_usage(
        self, tenant_id: UUID, workflow_id: UUID, *, steps: int = 0, tokens: int = 0
    ) -> dict[str, Any]:
        async with self._session(tenant_id) as s, s.begin():
            wf = await s.get(Workflow, workflow_id, with_for_update=True)
            if wf is None:
                return {}
            usage = dict(wf.usage or {})
            usage["steps"] = int(usage.get("steps", 0)) + steps
            usage["tokens"] = int(usage.get("tokens", 0)) + tokens
            wf.usage = usage  # also bumps updated_at (trigger): the stall sweep's heartbeat
            return usage

    async def begin_step(
        self,
        tenant_id: UUID,
        workflow_id: UUID,
        *,
        step_key: str,
        agent_id: str,
        input: dict[str, Any],
    ) -> StepRecord:
        async with self._session(tenant_id) as s, s.begin():
            prior = await s.scalar(
                select(WorkflowStep)
                .where(WorkflowStep.workflow_id == workflow_id, WorkflowStep.step_key == step_key)
                .order_by(WorkflowStep.attempt.desc())
                .limit(1)
                .with_for_update()
            )
            if prior is not None and prior.status == "waiting":
                prior.status = "running"
                return StepRecord(prior.id, prior.attempt)
            step = WorkflowStep(
                workflow_id=workflow_id,
                tenant_id=tenant_id,
                step_key=step_key,
                agent_id=agent_id,
                status="running",
                attempt=(prior.attempt + 1) if prior else 1,
                input=input,
                started_at=datetime.now(UTC),
            )
            s.add(step)
            await s.flush()
            return StepRecord(step.id, step.attempt)

    async def finish_step(
        self,
        tenant_id: UUID,
        step_id: UUID,
        *,
        status: StepStatus,
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status, "error": error}
        if output is not None:
            values["output"] = output
        if status in ("succeeded", "failed", "skipped"):
            values["finished_at"] = func.now()
        async with self._session(tenant_id) as s, s.begin():
            await s.execute(update(WorkflowStep).where(WorkflowStep.id == step_id).values(**values))

    async def append_message(self, envelope: AgentEnvelope) -> None:
        async with self._session(envelope.tenant_id) as s, s.begin():
            s.add(
                AgentMessage(
                    id=envelope.id,
                    workflow_id=envelope.workflow_id,
                    tenant_id=envelope.tenant_id,
                    correlation_id=envelope.correlation_id,
                    sender=envelope.sender,
                    recipient=envelope.recipient,
                    kind=envelope.kind,
                    intent=envelope.intent,
                    payload=envelope.payload,
                    trace_id=envelope.trace_id,
                    created_at=envelope.created_at,
                )
            )

    async def permission_overrides(self, tenant_id: UUID, agent_id: str) -> dict[str, str]:
        async with self._session(tenant_id) as s:
            rows = await s.execute(
                select(AgentPermission.tool_name, AgentPermission.mode).where(
                    AgentPermission.agent_id == agent_id
                )
            )
            return {tool: mode for tool, mode in rows.all()}

    async def get_or_create_invocation(self, new: NewInvocation) -> InvocationRecord:
        async with self._session(new.tenant_id) as s, s.begin():
            await s.execute(
                insert(ToolInvocation)
                .values(
                    tenant_id=new.tenant_id,
                    workflow_id=new.workflow_id,
                    step_id=new.step_id,
                    agent_id=new.agent_id,
                    tool_name=new.tool,
                    idempotency_key=new.idempotency_key,
                    args_redacted=new.args_redacted,
                    decision=new.decision,
                    status="pending",
                )
                .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
            )
            inv = await s.scalar(
                select(ToolInvocation).where(
                    ToolInvocation.tenant_id == new.tenant_id,
                    ToolInvocation.idempotency_key == new.idempotency_key,
                )
            )
            assert inv is not None
            status: InvocationStatus = inv.status
            return InvocationRecord(inv.id, status, inv.decision, inv.result)

    async def complete_invocation(
        self,
        tenant_id: UUID,
        invocation_id: UUID,
        *,
        status: InvocationStatus,
        decision: str,
        result: dict[str, Any] | None = None,
        result_redacted: dict[str, Any] | None = None,
        latency_ms: int | None = None,
        audit: AuditEntry | None = None,
    ) -> None:
        async with self._session(tenant_id) as s, s.begin():
            await s.execute(
                update(ToolInvocation)
                .where(ToolInvocation.id == invocation_id)
                .values(
                    status=status,
                    decision=decision,
                    result=result,
                    result_redacted=result_redacted,
                    latency_ms=latency_ms,
                )
            )
            if audit:
                await _audit(s, tenant_id, audit)

    async def ensure_approval(self, new: NewApproval, *, audit: AuditEntry) -> UUID:
        async with self._session(new.tenant_id) as s, s.begin():
            # Serialise concurrent requests for the same invocation.
            await s.scalar(
                select(ToolInvocation.id)
                .where(ToolInvocation.id == new.invocation_id)
                .with_for_update()
            )
            existing: UUID | None = await s.scalar(
                select(Approval.id).where(
                    Approval.tool_invocation_id == new.invocation_id, Approval.status == "PENDING"
                )
            )
            if existing is not None:
                return existing
            approval = Approval(
                tenant_id=new.tenant_id,
                workflow_id=new.workflow_id,
                tool_invocation_id=new.invocation_id,
                action_type=new.action_type,
                risk_reasons=new.risk_reasons,
                proposal=new.proposal,
                context=new.context,
                required_role=new.required_role,
                due_at=datetime.now(UTC) + APPROVAL_SLA,
            )
            s.add(approval)
            await s.flush()
            await _audit(
                s,
                new.tenant_id,
                AuditEntry(
                    actor_type=audit.actor_type,
                    actor_id=audit.actor_id,
                    action=audit.action,
                    resource_type="approval",
                    resource_id=str(approval.id),
                    details={**audit.details, "tool": new.action_type},
                    approval_id=approval.id,
                    trace_id=audit.trace_id,
                ),
            )
            return approval.id

    async def approval_status(self, tenant_id: UUID, invocation_id: UUID) -> str | None:
        async with self._session(tenant_id) as s:
            status: str | None = await s.scalar(
                select(Approval.status)
                .where(Approval.tool_invocation_id == invocation_id)
                .order_by(Approval.created_at.desc())
                .limit(1)
            )
            return status

    async def audit(self, tenant_id: UUID, entry: AuditEntry) -> None:
        async with self._session(tenant_id) as s, s.begin():
            await _audit(s, tenant_id, entry)
