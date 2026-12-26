"""Persistence the runtime needs, behind one interface.

``PostgresRuntimeStore`` (``pg_store``) is the production implementation: every method is one
tenant-scoped transaction under Row-Level Security. ``MemoryRuntimeStore`` implements the same
contract in memory for unit tests and local experiments; ``tests/test_store_contract.py`` runs
the same assertions against both.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import UUID

from aboa_agents.a2a import AgentEnvelope
from aboa_common.workflow_states import TERMINAL, WorkflowStatus

StepStatus = Literal["queued", "running", "succeeded", "failed", "skipped", "waiting"]
InvocationStatus = Literal["pending", "succeeded", "failed", "blocked"]
APPROVAL_SLA = timedelta(hours=4)  # RULE-09 default; escalation is Phase 3


@dataclass(frozen=True)
class WorkflowRecord:
    id: UUID
    tenant_id: UUID
    type: str
    status: WorkflowStatus
    autonomy_level: int
    trigger: dict[str, Any]
    thread_id: str
    budget: dict[str, Any]
    usage: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class StepRecord:
    id: UUID
    attempt: int


@dataclass(frozen=True)
class InvocationRecord:
    id: UUID
    status: InvocationStatus
    decision: str
    result: dict[str, Any] | None


@dataclass(frozen=True)
class AuditEntry:
    actor_type: Literal["user", "agent", "system"]
    actor_id: str
    action: str
    resource_type: str
    resource_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    approval_id: UUID | None = None
    trace_id: str | None = None


@dataclass(frozen=True)
class NewInvocation:
    tenant_id: UUID
    workflow_id: UUID
    step_id: UUID | None
    agent_id: str
    tool: str
    idempotency_key: str
    args_redacted: dict[str, Any]
    decision: str


@dataclass(frozen=True)
class NewApproval:
    tenant_id: UUID
    workflow_id: UUID
    invocation_id: UUID
    action_type: str
    risk_reasons: list[str]
    proposal: dict[str, Any]
    context: dict[str, Any]
    required_role: str = "approver"


class RuntimeStore(Protocol):
    async def get_workflow(self, tenant_id: UUID, workflow_id: UUID) -> WorkflowRecord | None: ...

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
        """Compare-and-set status change; returns False if the current status is not allowed."""
        ...

    async def record_usage(
        self, tenant_id: UUID, workflow_id: UUID, *, steps: int = 0, tokens: int = 0
    ) -> dict[str, Any]: ...

    async def begin_step(
        self,
        tenant_id: UUID,
        workflow_id: UUID,
        *,
        step_key: str,
        agent_id: str,
        input: dict[str, Any],
    ) -> StepRecord:
        """Start (or resume) a step. A step parked in ``waiting`` keeps its attempt number;
        any other prior attempt (crashed while running, failed, or finished but never
        checkpointed) gets a new attempt."""
        ...

    async def finish_step(
        self,
        tenant_id: UUID,
        step_id: UUID,
        *,
        status: StepStatus,
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None: ...

    async def append_message(self, envelope: AgentEnvelope) -> None: ...

    async def permission_overrides(self, tenant_id: UUID, agent_id: str) -> dict[str, str]: ...

    async def get_or_create_invocation(self, new: NewInvocation) -> InvocationRecord:
        """Idempotent on (tenant, idempotency key): a replay returns the existing row."""
        ...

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
        """Record the outcome and its audit entry atomically."""
        ...

    async def ensure_approval(self, new: NewApproval, *, audit: AuditEntry) -> UUID:
        """Return the open approval for the invocation, creating it (and auditing) if needed."""
        ...

    async def approval_status(self, tenant_id: UUID, invocation_id: UUID) -> str | None:
        """Status of the latest approval for an invocation, or None if there is none."""
        ...

    async def audit(self, tenant_id: UUID, entry: AuditEntry) -> None: ...


# ---------------------------------------------------------------------------------------------
# In-memory implementation
# ---------------------------------------------------------------------------------------------


@dataclass
class _Step:
    id: UUID
    workflow_id: UUID
    step_key: str
    agent_id: str
    attempt: int
    status: StepStatus
    input: dict[str, Any]
    output: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class _Invocation:
    id: UUID
    new: NewInvocation
    status: InvocationStatus = "pending"
    decision: str = "ALLOW"
    result: dict[str, Any] | None = None
    result_redacted: dict[str, Any] | None = None
    latency_ms: int | None = None


@dataclass
class _Approval:
    id: UUID
    new: NewApproval
    status: str = "PENDING"
    due_at: datetime = field(default_factory=lambda: datetime.now(UTC) + APPROVAL_SLA)


@dataclass
class MemoryRuntimeStore:
    workflows: dict[UUID, WorkflowRecord] = field(default_factory=dict)
    steps: dict[UUID, _Step] = field(default_factory=dict)
    messages: list[AgentEnvelope] = field(default_factory=list)
    invocations: dict[UUID, _Invocation] = field(default_factory=dict)
    approvals: dict[UUID, _Approval] = field(default_factory=dict)
    audit_log: list[tuple[UUID, AuditEntry]] = field(default_factory=list)
    overrides: dict[tuple[UUID, str], dict[str, str]] = field(default_factory=dict)
    errors: dict[UUID, str | None] = field(default_factory=dict)
    results: dict[UUID, dict[str, Any] | None] = field(default_factory=dict)

    # Test helpers ---------------------------------------------------------------------------
    def add_workflow(
        self,
        *,
        tenant_id: UUID | None = None,
        type: str = "demo_inquiry",
        trigger: dict[str, Any] | None = None,
        autonomy_level: int = 2,
        status: WorkflowStatus = WorkflowStatus.PENDING,
        budget: dict[str, Any] | None = None,
    ) -> WorkflowRecord:
        wf_id = uuid.uuid4()
        record = WorkflowRecord(
            id=wf_id,
            tenant_id=tenant_id or uuid.uuid4(),
            type=type,
            status=status,
            autonomy_level=autonomy_level,
            trigger=trigger or {},
            thread_id=f"wf-{wf_id}",
            budget=budget or {"max_steps": 60, "max_tokens": 400000, "max_minutes": 20160},
            usage={"steps": 0, "tokens": 0, "cost_usd": 0},
            created_at=datetime.now(UTC),
        )
        self.workflows[wf_id] = record
        return record

    def set_status(self, workflow_id: UUID, status: WorkflowStatus) -> None:
        wf = self.workflows[workflow_id]
        self.workflows[workflow_id] = _replace(wf, status=status)

    def decide_approval(self, approval_id: UUID, status: str) -> None:
        self.approvals[approval_id].status = status

    def steps_for(self, workflow_id: UUID, step_key: str | None = None) -> list[_Step]:
        return sorted(
            (
                s
                for s in self.steps.values()
                if s.workflow_id == workflow_id and (step_key is None or s.step_key == step_key)
            ),
            key=lambda s: (s.step_key, s.attempt),
        )

    def actions(self, tenant_id: UUID) -> list[str]:
        return [e.action for t, e in self.audit_log if t == tenant_id]

    # Contract ------------------------------------------------------------------------------
    async def get_workflow(self, tenant_id: UUID, workflow_id: UUID) -> WorkflowRecord | None:
        wf = self.workflows.get(workflow_id)
        return wf if wf and wf.tenant_id == tenant_id else None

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
        wf = await self.get_workflow(tenant_id, workflow_id)
        if wf is None or wf.status not in allowed_from:
            return False
        self.workflows[workflow_id] = _replace(wf, status=to)
        self.errors[workflow_id] = error
        if result is not None:
            self.results[workflow_id] = result
        if audit:
            self.audit_log.append((tenant_id, audit))
        return True

    async def record_usage(
        self, tenant_id: UUID, workflow_id: UUID, *, steps: int = 0, tokens: int = 0
    ) -> dict[str, Any]:
        wf = self.workflows[workflow_id]
        usage = dict(wf.usage)
        usage["steps"] = int(usage.get("steps", 0)) + steps
        usage["tokens"] = int(usage.get("tokens", 0)) + tokens
        self.workflows[workflow_id] = _replace(wf, usage=usage)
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
        prior = self.steps_for(workflow_id, step_key)
        if prior and prior[-1].status == "waiting":
            prior[-1].status = "running"
            return StepRecord(prior[-1].id, prior[-1].attempt)
        attempt = prior[-1].attempt + 1 if prior else 1
        step = _Step(uuid.uuid4(), workflow_id, step_key, agent_id, attempt, "running", input)
        self.steps[step.id] = step
        return StepRecord(step.id, attempt)

    async def finish_step(
        self,
        tenant_id: UUID,
        step_id: UUID,
        *,
        status: StepStatus,
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        step = self.steps[step_id]
        step.status, step.output, step.error = status, output, error

    async def append_message(self, envelope: AgentEnvelope) -> None:
        self.messages.append(envelope)

    async def permission_overrides(self, tenant_id: UUID, agent_id: str) -> dict[str, str]:
        return dict(self.overrides.get((tenant_id, agent_id), {}))

    async def get_or_create_invocation(self, new: NewInvocation) -> InvocationRecord:
        for inv in self.invocations.values():
            if (inv.new.tenant_id, inv.new.idempotency_key) == (new.tenant_id, new.idempotency_key):
                return InvocationRecord(inv.id, inv.status, inv.decision, inv.result)
        inv = _Invocation(uuid.uuid4(), new, decision=new.decision)
        self.invocations[inv.id] = inv
        return InvocationRecord(inv.id, inv.status, inv.decision, None)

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
        inv = self.invocations[invocation_id]
        inv.status, inv.decision, inv.result = status, decision, result
        inv.result_redacted, inv.latency_ms = result_redacted, latency_ms
        if audit:
            self.audit_log.append((tenant_id, audit))

    async def ensure_approval(self, new: NewApproval, *, audit: AuditEntry) -> UUID:
        for a in self.approvals.values():
            if a.new.invocation_id == new.invocation_id and a.status == "PENDING":
                return a.id
        approval = _Approval(uuid.uuid4(), new)
        self.approvals[approval.id] = approval
        self.audit_log.append((new.tenant_id, _with_approval(audit, approval.id, new.action_type)))
        return approval.id

    async def approval_status(self, tenant_id: UUID, invocation_id: UUID) -> str | None:
        matches = [a for a in self.approvals.values() if a.new.invocation_id == invocation_id]
        return matches[-1].status if matches else None

    async def audit(self, tenant_id: UUID, entry: AuditEntry) -> None:
        self.audit_log.append((tenant_id, entry))


def _replace(wf: WorkflowRecord, **changes: Any) -> WorkflowRecord:
    from dataclasses import replace

    return replace(wf, **changes)


def _with_approval(entry: AuditEntry, approval_id: UUID, tool: str) -> AuditEntry:
    from dataclasses import replace

    return replace(
        entry,
        approval_id=approval_id,
        resource_type="approval",
        resource_id=str(approval_id),
        details={**entry.details, "tool": tool},
    )


RUNNABLE = frozenset(
    {
        WorkflowStatus.PENDING,
        WorkflowStatus.RUNNING,
        WorkflowStatus.RETRYING,
        WorkflowStatus.WAITING_APPROVAL,
        WorkflowStatus.WAITING_EVENT,
    }
)
"""Statuses from which the runner may (re)start execution."""

HALTED = frozenset({WorkflowStatus.PAUSED}) | TERMINAL
"""Statuses at which a running graph must stop at the next node boundary."""
