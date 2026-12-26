"""Postgres-backed timer repository (cross-tenant reads via SECURITY DEFINER functions)."""

from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aboa_common import timers
from aboa_common.db.models import Timer
from aboa_common.db.session import tenant_session
from aboa_common.workflow_states import WorkflowStatus
from aboa_scheduler.service import StalledWorkflow


class PostgresTimerRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def scheduled(self) -> list[timers.TimerRef]:
        async with self.sessions() as s:
            rows = await s.execute(
                text(
                    "SELECT id, tenant_id, workflow_id, kind, due_at, payload "
                    "FROM aboa_scheduled_timers()"
                )
            )
            return [
                timers.TimerRef(r.id, r.tenant_id, r.workflow_id, r.kind, r.due_at, dict(r.payload))
                for r in rows
            ]

    async def mark_fired(self, timer: timers.TimerRef) -> bool:
        async with tenant_session(self.sessions, timer.tenant_id) as s, s.begin():
            changed = await s.scalar(
                update(Timer)
                .where(Timer.id == timer.id, Timer.status == "scheduled")
                .values(status="fired", fired_at=func.now())
                .returning(Timer.id)
                .execution_options(synchronize_session=False)
            )
            return changed is not None

    async def stalled_workflows(self, idle_seconds: int) -> list[StalledWorkflow]:
        async with self.sessions() as s:
            rows = await s.execute(
                text("SELECT workflow_id, tenant_id, status FROM aboa_stalled_workflows(:idle)"),
                {"idle": idle_seconds},
            )
            return [
                StalledWorkflow(r.workflow_id, r.tenant_id, WorkflowStatus(r.status)) for r in rows
            ]

    async def timer_status(self, tenant_id: UUID, timer_id: UUID) -> str | None:
        async with tenant_session(self.sessions, tenant_id) as s:
            status: str | None = await s.scalar(select(Timer.status).where(Timer.id == timer_id))
            return status
