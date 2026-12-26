import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from aboa_common.db import migrate, seed
from aboa_testing.fixtures import ADMIN_URL, ProvisionedDatabase

pytestmark = pytest.mark.db


@pytest.fixture
async def scratch_url() -> AsyncIterator[str]:
    assert ADMIN_URL
    name = f"aboa_scratch_{uuid.uuid4().hex[:8]}"
    admin = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'CREATE DATABASE "{name}"'))
    yield make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    await admin.dispose()


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        names = {r[0] for r in rows}
    await engine.dispose()
    return names - {"alembic_version"}


async def test_migrations_roundtrip(scratch_url: str) -> None:
    await asyncio.to_thread(migrate.upgrade, scratch_url)
    assert {"workflows", "audit_log", "kb_chunks", "memory_facts"} <= await _tables(scratch_url)
    await asyncio.to_thread(migrate.downgrade, scratch_url, "base")
    assert await _tables(scratch_url) == set()
    await asyncio.to_thread(migrate.upgrade, scratch_url)
    assert "workflows" in await _tables(scratch_url)


async def test_seed_is_idempotent(database: ProvisionedDatabase) -> None:
    await seed.seed(database.owner_url)
    await seed.seed(database.owner_url)
    engine = create_async_engine(database.owner_url)
    async with engine.connect() as conn:
        users = await conn.scalar(
            text("SELECT count(*) FROM users WHERE tenant_id = :t"), {"t": seed.DEMO_TENANT}
        )
        workflows = await conn.scalar(
            text("SELECT count(*) FROM workflows WHERE tenant_id = :t"), {"t": seed.DEMO_TENANT}
        )
    await engine.dispose()
    assert users == len(seed.DEMO_USERS)
    assert workflows == 3
