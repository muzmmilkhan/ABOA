from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from aboa_api.auth.rbac import Principal, Role
from aboa_api.deps import DbSession, require
from aboa_api.schemas.audit import AuditEntry, AuditPage, ChainStatus
from aboa_common.audit import verify_chain
from aboa_common.db.models import AuditLog

router = APIRouter(prefix="/audit", tags=["audit"])
Auditor = Annotated[Principal, Depends(require(Role.SECURITY_AUDITOR))]


@router.get("")
async def search_audit(
    _: Auditor,
    session: DbSession,
    actor: str | None = None,
    action: str | None = None,
    resource_id: str | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    before_id: int | None = None,
) -> AuditPage:
    q = select(AuditLog)
    if actor:
        q = q.where(AuditLog.actor_id == actor)
    if action:
        q = q.where(AuditLog.action == action)
    if resource_id:
        q = q.where(AuditLog.resource_id == resource_id)
    if from_:
        q = q.where(AuditLog.created_at >= from_)
    if to:
        q = q.where(AuditLog.created_at < to)
    if before_id:
        q = q.where(AuditLog.id < before_id)
    rows = list((await session.scalars(q.order_by(AuditLog.id.desc()).limit(limit + 1))).all())
    next_cursor = rows[limit - 1].id if len(rows) > limit else None
    return AuditPage(
        items=[AuditEntry.model_validate(r) for r in rows[:limit]], next_cursor=next_cursor
    )


@router.get("/verify")
async def verify(principal: Auditor, session: DbSession) -> ChainStatus:
    """Recompute the tenant's hash chain to detect tampering."""
    result = await verify_chain(session, principal.tenant_id)
    return ChainStatus(
        ok=result.ok, checked=result.checked, first_invalid_id=result.first_invalid_id
    )
