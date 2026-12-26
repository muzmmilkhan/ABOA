"""Workflow use cases. Each mutating call commits the business change and its audit entry in
one transaction, then notifies the runtime (Redis stream) and the UI (pub/sub).

If Redis is unavailable after commit, the workflow row is still correct; the runtime's
recovery sweep (Phase 2) re-enqueues non-terminal workflows with no live runner (ADR-003).
"""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aboa_api.auth.rbac import Principal, Role
from aboa_api.errors import ProblemError
from aboa_api.schemas.workflows import (
    StartWorkflowRequest,
    Timeline,
    TimelineEntry,
    WorkflowDetail,
    WorkflowPage,
    WorkflowStepOut,
    WorkflowSummary,
)
from aboa_api.services import cursor as cursor_codec
from aboa_common import audit
from aboa_common.bus import events, streams
from aboa_common.db.models import AgentMessage, ToolInvocation, Workflow, WorkflowStep
from aboa_common.workflow_states import OPERATOR_TRANSITIONS, TERMINAL, WorkflowStatus

log = logging.getLogger(__name__)


def _not_found() -> ProblemError:
    return ProblemError(404, "Not Found", "Workflow not found")


async def _notify(
    redis: Redis, principal: Principal, wf: Workflow, command: streams.TaskCommand | None
) -> None:
    try:
        if command is not None:
            await streams.enqueue(redis, command)
        await events.publish(
            redis,
            events.UiEvent(
                type="workflow.updated",
                tenant_id=principal.tenant_id,
                data={"id": str(wf.id), "status": wf.status.value},
            ),
        )
    except RedisError:
        log.warning("post-commit notification failed", extra={"workflow_id": str(wf.id)})


async def start(
    session: AsyncSession, redis: Redis, principal: Principal, req: StartWorkflowRequest
) -> Workflow:
    wf_id = uuid.uuid4()
    wf = Workflow(
        id=wf_id,
        tenant_id=principal.tenant_id,
        type=req.type,
        status=WorkflowStatus.PENDING,
        autonomy_level=req.autonomy_level,
        customer_id=req.customer_id,
        owner_user_id=principal.user_id,
        trigger=req.trigger,
        thread_id=f"wf-{wf_id}",
    )
    session.add(wf)
    await session.flush()
    await audit.record(
        session,
        tenant_id=principal.tenant_id,
        actor_type="user",
        actor_id=principal.actor_id,
        action="workflow.start",
        resource_type="workflow",
        resource_id=str(wf.id),
        details={"type": req.type, "autonomy_level": req.autonomy_level},
    )
    await session.commit()
    await session.refresh(wf)
    await _notify(
        redis,
        principal,
        wf,
        streams.TaskCommand(cmd="start", workflow_id=wf.id, tenant_id=principal.tenant_id),
    )
    return wf


async def list_page(
    session: AsyncSession,
    *,
    status: list[WorkflowStatus] | None,
    type_: str | None,
    owner: UUID | None,
    created_from: datetime | None,
    created_to: datetime | None,
    limit: int,
    cursor: str | None,
) -> WorkflowPage:
    q = select(Workflow)
    if status:
        q = q.where(Workflow.status.in_(status))
    if type_:
        q = q.where(Workflow.type == type_)
    if owner:
        q = q.where(Workflow.owner_user_id == owner)
    if created_from:
        q = q.where(Workflow.created_at >= created_from)
    if created_to:
        q = q.where(Workflow.created_at < created_to)
    if cursor:
        ts, last_id = cursor_codec.decode(cursor)
        q = q.where(
            or_(Workflow.created_at < ts, and_(Workflow.created_at == ts, Workflow.id < last_id))
        )
    q = q.order_by(Workflow.created_at.desc(), Workflow.id.desc()).limit(limit + 1)
    rows = list((await session.scalars(q)).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = cursor_codec.encode(rows[-1].created_at, rows[-1].id)
    return WorkflowPage(
        items=[WorkflowSummary.model_validate(r) for r in rows], next_cursor=next_cursor
    )


async def get(session: AsyncSession, workflow_id: UUID) -> Workflow:
    wf = await session.get(Workflow, workflow_id)
    if wf is None:  # RLS makes other tenants' workflows indistinguishable from missing ones
        raise _not_found()
    return wf


async def detail(session: AsyncSession, workflow_id: UUID) -> WorkflowDetail:
    wf = await get(session, workflow_id)
    steps = (
        await session.scalars(
            select(WorkflowStep)
            .where(WorkflowStep.workflow_id == workflow_id)
            .order_by(WorkflowStep.started_at.asc().nulls_last(), WorkflowStep.step_key)
        )
    ).all()
    return WorkflowDetail.model_validate(
        {
            **WorkflowSummary.model_validate(wf).model_dump(),
            "plan": wf.plan,
            "result": wf.result,
            "budget": wf.budget,
            "usage": wf.usage,
            "error": wf.error,
            "steps": [WorkflowStepOut.model_validate(s) for s in steps],
        }
    )


async def timeline(session: AsyncSession, workflow_id: UUID) -> Timeline:
    await get(session, workflow_id)
    entries: list[TimelineEntry] = []
    for s in await session.scalars(
        select(WorkflowStep).where(WorkflowStep.workflow_id == workflow_id)
    ):
        if s.started_at:
            entries.append(
                TimelineEntry(
                    at=s.started_at,
                    kind="step",
                    agent=s.agent_id,
                    title=s.step_key,
                    status=s.status,
                    data={"attempt": s.attempt, "error": s.error},
                )
            )
    for m in await session.scalars(
        select(AgentMessage).where(AgentMessage.workflow_id == workflow_id)
    ):
        entries.append(
            TimelineEntry(
                at=m.created_at,
                kind="message",
                agent=m.sender,
                title=f"{m.kind}: {m.intent} → {m.recipient}",
                data={"correlation_id": str(m.correlation_id), "payload": m.payload},
            )
        )
    for t in await session.scalars(
        select(ToolInvocation).where(ToolInvocation.workflow_id == workflow_id)
    ):
        entries.append(
            TimelineEntry(
                at=t.created_at,
                kind="tool_call",
                agent=t.agent_id,
                title=t.tool_name,
                status=t.status,
                data={"decision": t.decision, "latency_ms": t.latency_ms},
            )
        )
    entries.sort(key=lambda e: e.at)
    return Timeline(workflow_id=workflow_id, entries=entries)


def _can_operate(principal: Principal, wf: Workflow) -> bool:
    if principal.has(Role.ADMIN):
        return True
    return principal.has(Role.REP) and wf.owner_user_id == principal.user_id


async def transition(
    session: AsyncSession,
    redis: Redis,
    principal: Principal,
    workflow_id: UUID,
    action: str,
    payload: dict[str, Any] | None = None,
) -> Workflow:
    """Apply an operator action atomically (compare-and-set on current status)."""
    allowed_from, target = OPERATOR_TRANSITIONS[action]
    wf = await get(session, workflow_id)
    if action == "retry_step":
        if not principal.has(Role.ADMIN):
            raise ProblemError(403, "Forbidden", "Retrying steps requires the admin role")
    elif not _can_operate(principal, wf):
        raise ProblemError(403, "Forbidden", "Only the workflow owner or an admin can do this")

    previous = wf.status  # capture before the ORM synchronises the update into ``wf``
    values: dict[str, Any] = {"status": target}
    if target in TERMINAL:
        values["completed_at"] = datetime.now(UTC)
    result = await session.execute(
        update(Workflow)
        .where(Workflow.id == workflow_id, Workflow.status.in_(allowed_from))
        .values(**values)
        .returning(Workflow.id)
    )
    if result.scalar_one_or_none() is None:
        await session.rollback()
        current = await session.scalar(select(Workflow.status).where(Workflow.id == workflow_id))
        if current is None:
            raise _not_found()
        raise ProblemError(
            409,
            "Conflict",
            f"Cannot {action.replace('_', ' ')} a workflow in status {current.value}",
            extra={"current_status": current.value},
        )
    await audit.record(
        session,
        tenant_id=principal.tenant_id,
        actor_type="user",
        actor_id=principal.actor_id,
        action=f"workflow.{action}",
        resource_type="workflow",
        resource_id=str(workflow_id),
        details={"from": previous.value, "to": target.value, **(payload or {})},
    )
    await session.commit()
    await session.refresh(wf)
    await _notify(
        redis,
        principal,
        wf,
        streams.TaskCommand(
            cmd=cast(streams.Command, action),
            workflow_id=workflow_id,
            tenant_id=principal.tenant_id,
            payload=payload or {},
        ),
    )
    return wf
