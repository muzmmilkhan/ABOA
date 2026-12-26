"""Append-only, hash-chained audit log (BR-13, LLD section 2.2).

Each entry's hash covers its content and the previous entry's hash for the same tenant, so any
edit, deletion, or reordering breaks verification. Appends are serialised per tenant with a
transaction-scoped advisory lock; the lock is released when the caller's transaction ends, so
the audit row commits atomically with the business change it records.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aboa_common.db.models import AuditLog

ActorType = Literal["user", "agent", "system"]


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(entry: dict[str, Any], prev_hash: str | None) -> str:
    payload = _canonical({**entry, "prev_hash": prev_hash})
    return hashlib.sha256(payload.encode()).hexdigest()


def _hash_fields(row: AuditLog) -> dict[str, Any]:
    return {
        "tenant_id": str(row.tenant_id),
        "actor_type": row.actor_type,
        "actor_id": row.actor_id,
        "action": row.action,
        "resource_type": row.resource_type,
        "resource_id": row.resource_id,
        "details": row.details,
        "approval_id": str(row.approval_id) if row.approval_id else None,
        "trace_id": row.trace_id,
        "created_at": row.created_at.astimezone(UTC).isoformat(),
    }


async def record(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    actor_type: ActorType,
    actor_id: str,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
    approval_id: UUID | None = None,
    trace_id: str | None = None,
) -> AuditLog:
    """Append an audit entry inside the caller's transaction (caller commits)."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"audit:{tenant_id}"}
    )
    prev_hash = await session.scalar(
        select(AuditLog.hash)
        .where(AuditLog.tenant_id == tenant_id)
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    row = AuditLog(
        tenant_id=tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        # Round-trip through JSON so the hashed form equals what JSONB will return.
        details=json.loads(_canonical(details or {})),
        approval_id=approval_id,
        trace_id=trace_id,
        created_at=datetime.now(UTC),
        prev_hash=prev_hash,
        hash="",
    )
    row.hash = compute_hash(_hash_fields(row), prev_hash)
    session.add(row)
    await session.flush()
    return row


@dataclass(frozen=True)
class ChainVerification:
    ok: bool
    checked: int
    first_invalid_id: int | None = None


async def verify_chain(session: AsyncSession, tenant_id: UUID) -> ChainVerification:
    rows = await session.stream_scalars(
        select(AuditLog).where(AuditLog.tenant_id == tenant_id).order_by(AuditLog.id)
    )
    prev: str | None = None
    checked = 0
    async for row in rows:
        checked += 1
        if row.prev_hash != prev or row.hash != compute_hash(_hash_fields(row), prev):
            return ChainVerification(ok=False, checked=checked, first_invalid_id=row.id)
        prev = row.hash
    return ChainVerification(ok=True, checked=checked)
