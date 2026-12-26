"""Async engine/session factories with per-transaction tenant scoping for Row-Level Security.

Every transaction opened by a session whose ``info["tenant_id"]`` is set runs
``set_config('app.tenant_id', <tenant>, true)`` first. The setting is transaction-local, so it
can never leak to another request through the connection pool.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine
from sqlalchemy.orm import Session, SessionTransaction


class TenantScopedSession(Session):
    """Sync session class behind AsyncSession; carries the tenant for RLS."""


@event.listens_for(TenantScopedSession, "after_begin")
def _apply_tenant(session: Session, _tx: SessionTransaction, connection: Connection) -> None:
    tenant_id = session.info.get("tenant_id")
    if tenant_id:
        connection.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
        )


def create_engine(url: str, **kwargs: Any) -> AsyncEngine:
    kwargs.setdefault("pool_pre_ping", True)
    return _create_async_engine(url, **kwargs)


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        engine, expire_on_commit=False, sync_session_class=TenantScopedSession
    )


@asynccontextmanager
async def tenant_session(
    factory: async_sessionmaker[AsyncSession], tenant_id: UUID | str
) -> AsyncIterator[AsyncSession]:
    async with factory(info={"tenant_id": str(tenant_id)}) as session:
        yield session
