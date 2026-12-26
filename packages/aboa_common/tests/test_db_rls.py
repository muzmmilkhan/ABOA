"""Phase 1 exit gate: Row-Level Security tenant isolation (connects as the non-owner app role)."""

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from aboa_common import audit
from aboa_common.db import create_engine, create_sessionmaker, tenant_session
from aboa_common.db.models import AuditLog, Workflow
from aboa_testing.fixtures import ProvisionedDatabase

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
async def app_factory(
    database: ProvisionedDatabase,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(database.app_url)
    yield create_sessionmaker(engine)
    await engine.dispose()


async def _workflow(owner_engine: AsyncEngine, tenant_id: object) -> str:
    thread = f"t-{uuid4()}"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO workflows (tenant_id, type, trigger, thread_id) "
                "VALUES (:t, 'sales_inquiry', '{}', :th)"
            ),
            {"t": tenant_id, "th": thread},
        )
    return thread


async def test_tenant_isolation(app_factory, owner_engine, make_tenant) -> None:
    a, b = await make_tenant(u=["admin"]), await make_tenant(u=["admin"])
    thread_a, thread_b = await _workflow(owner_engine, a.id), await _workflow(owner_engine, b.id)

    # No tenant context: nothing is visible.
    async with app_factory() as s:
        assert await s.scalar(select(func.count()).select_from(Workflow)) == 0

    async with tenant_session(app_factory, a.id) as s:
        threads = set((await s.scalars(select(Workflow.thread_id))).all())
        assert thread_a in threads and thread_b not in threads
        assert all(t == a.id for t in (await s.scalars(select(Workflow.tenant_id))).all())

        # Writes to another tenant's rows silently affect nothing...
        res = await s.execute(
            update(Workflow).where(Workflow.thread_id == thread_b).values(type="hijacked")
        )
        assert res.rowcount == 0
        await s.commit()

        # ...and the tenant survives commit (fresh transaction re-applies it).
        assert await s.scalar(select(func.count()).where(Workflow.thread_id == thread_a)) == 1

    # Inserting a row for another tenant violates the WITH CHECK policy.
    async with tenant_session(app_factory, a.id) as s:
        s.add(Workflow(tenant_id=b.id, type="x", trigger={}, thread_id=f"t-{uuid4()}"))
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()

    async with owner_engine.connect() as conn:
        assert (
            await conn.scalar(
                text("SELECT type FROM workflows WHERE thread_id = :t"), {"t": thread_b}
            )
        ) == "sales_inquiry"


async def test_tenant_setting_does_not_leak_through_pool(app_factory, make_tenant) -> None:
    a = await make_tenant(u=["admin"])
    async with tenant_session(app_factory, a.id) as s:
        await s.execute(select(1))
    for _ in range(3):  # same pooled connections, no tenant
        async with app_factory() as s:
            assert await s.scalar(text("SELECT current_setting('app.tenant_id', true)")) in (
                None,
                "",
            )


async def test_audit_log_is_append_only_for_app(app_factory, make_tenant) -> None:
    a = await make_tenant(u=["admin"])
    async with tenant_session(app_factory, a.id) as s:
        await audit.record(
            s, tenant_id=a.id, actor_type="system", actor_id="test", action="t", resource_type="x"
        )
        await s.commit()
    for stmt in ("UPDATE audit_log SET action = 'tampered'", "DELETE FROM audit_log"):
        async with tenant_session(app_factory, a.id) as s:
            with pytest.raises(ProgrammingError, match="permission denied"):
                await s.execute(text(stmt))


async def test_audit_chain_verifies_and_detects_tampering(
    app_factory, owner_engine, make_tenant
) -> None:
    a, b = await make_tenant(u=["admin"]), await make_tenant(u=["admin"])
    for tenant in (a, b, a, a):
        async with tenant_session(app_factory, tenant.id) as s:
            await audit.record(
                s,
                tenant_id=tenant.id,
                actor_type="user",
                actor_id="user:1",
                action="workflow.start",
                resource_type="workflow",
                details={"n": 1, "nested": {"z": [1, 2], "a": None}},
            )
            await s.commit()

    async with tenant_session(app_factory, a.id) as s:
        ok = await audit.verify_chain(s, a.id)
        assert ok.ok and ok.checked == 3
        first = await s.scalar(
            select(AuditLog).where(AuditLog.tenant_id == a.id).order_by(AuditLog.id)
        )
        assert first is not None and first.prev_hash is None

    async with owner_engine.begin() as conn:  # an attacker with DB owner access edits a row
        await conn.execute(
            text(
                "UPDATE audit_log SET details = '{\"n\": 2}' WHERE id = "
                "(SELECT max(id) FROM audit_log WHERE tenant_id = :t)"
            ),
            {"t": a.id},
        )
    async with tenant_session(app_factory, a.id) as s:
        bad = await audit.verify_chain(s, a.id)
        assert not bad.ok and bad.checked == 3
    async with tenant_session(app_factory, b.id) as s:
        assert (await audit.verify_chain(s, b.id)).ok


async def test_every_tenant_table_has_rls(owner_engine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relrowsecurity "
                    "AND EXISTS (SELECT 1 FROM information_schema.columns col WHERE "
                    "col.table_name = c.relname AND col.column_name = 'tenant_id')"
                )
            )
        ).all()
    assert rows == [], f"tenant tables without RLS: {rows}"
