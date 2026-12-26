"""ORM models for the tables used by services (schema of record: migrations/0001)."""

from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import ARRAY, BigInteger, ForeignKey, Numeric, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import CITEXT, ENUM, JSONB, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from aboa_common.workflow_states import WorkflowStatus

TS = TIMESTAMP(timezone=True)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        UUID: PG_UUID(as_uuid=True),
        dict[str, Any]: JSONB,
        datetime: TS,
    }


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    name: Mapped[str] = mapped_column(Text)
    region: Mapped[str] = mapped_column(Text, server_default="eu")
    settings: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    email: Mapped[str] = mapped_column(CITEXT)
    display_name: Mapped[str | None] = mapped_column(Text)
    roles: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{viewer}")
    oidc_sub: Mapped[str | None] = mapped_column(Text)
    manager_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class Workflow(Base):
    __tablename__ = "workflows"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    type: Mapped[str] = mapped_column(Text)
    status: Mapped[WorkflowStatus] = mapped_column(
        ENUM(WorkflowStatus, name="workflow_status", create_type=False),
        server_default=WorkflowStatus.PENDING.value,
    )
    autonomy_level: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    customer_id: Mapped[UUID | None] = mapped_column(ForeignKey("customers.id"))
    owner_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    trigger: Mapped[dict[str, Any]]
    plan: Mapped[dict[str, Any] | None]
    result: Mapped[dict[str, Any] | None]
    budget: Mapped[dict[str, Any]] = mapped_column(
        server_default='{"max_steps":60,"max_tokens":400000,"max_minutes":20160}'
    )
    usage: Mapped[dict[str, Any]] = mapped_column(
        server_default='{"steps":0,"tokens":0,"cost_usd":0}'
    )
    thread_id: Mapped[str] = mapped_column(Text, unique=True)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")
    completed_at: Mapped[datetime | None]


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    primary_email: Mapped[str | None] = mapped_column(CITEXT)
    domain: Mapped[str | None] = mapped_column(Text)
    crm_ref: Mapped[str | None] = mapped_column(Text)
    opted_out: Mapped[bool] = mapped_column(server_default="false")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")


class WorkflowStep(Base):
    __tablename__ = "workflow_steps"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    step_key: Mapped[str] = mapped_column(Text)
    agent_id: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    input: Mapped[dict[str, Any] | None]
    output: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(Text)
    tokens_in: Mapped[int] = mapped_column(server_default="0")
    tokens_out: Mapped[int] = mapped_column(server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 5), server_default="0")
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class AgentMessage(Base):
    __tablename__ = "agent_messages"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    correlation_id: Mapped[UUID]
    sender: Mapped[str] = mapped_column(Text)
    recipient: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]]
    trace_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class ToolInvocation(Base):
    __tablename__ = "tool_invocations"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    workflow_id: Mapped[UUID | None] = mapped_column(ForeignKey("workflows.id"))
    step_id: Mapped[UUID | None] = mapped_column(ForeignKey("workflow_steps.id"))
    agent_id: Mapped[str] = mapped_column(Text)
    tool_name: Mapped[str] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(Text)
    args_redacted: Mapped[dict[str, Any]]
    decision: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    result_redacted: Mapped[dict[str, Any] | None]
    result: Mapped[dict[str, Any] | None]  # full result, for crash replay (migration 0003)
    latency_ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id"))
    tool_invocation_id: Mapped[UUID | None] = mapped_column(ForeignKey("tool_invocations.id"))
    action_type: Mapped[str] = mapped_column(Text)
    risk_reasons: Mapped[list[str]] = mapped_column(ARRAY(Text))
    proposal: Mapped[dict[str, Any]]
    context: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(Text, server_default="PENDING")
    assignee_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    required_role: Mapped[str] = mapped_column(Text, server_default="approver")
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decision_payload: Mapped[dict[str, Any] | None]
    due_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class AgentPermission(Base):
    __tablename__ = "agent_permissions"
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_name: Mapped[str] = mapped_column(Text, primary_key=True)
    mode: Mapped[str] = mapped_column(Text)
    constraints: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    updated_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")


class Timer(Base):
    __tablename__ = "timers"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default="gen_random_uuid()")
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime]
    payload: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    status: Mapped[str] = mapped_column(Text, server_default="scheduled")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    fired_at: Mapped[datetime | None]


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    resource_type: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]]
    approval_id: Mapped[UUID | None]
    trace_id: Mapped[str | None] = mapped_column(Text)
    prev_hash: Mapped[str | None] = mapped_column(Text)
    hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime]
