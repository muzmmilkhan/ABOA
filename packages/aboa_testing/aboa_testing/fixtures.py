"""Shared pytest fixtures.

Database tests (marker ``db``) need a PostgreSQL server with pgvector. Set
``ABOA_TEST_DATABASE_URL`` to a superuser/owner URL, e.g.
``postgresql+asyncpg://aboa:aboa@localhost:5432/postgres``. Each session creates and drops its
own database. The app under test connects as a separate non-owner login role, so Row-Level
Security is enforced exactly as in production.
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

ADMIN_URL = os.environ.get("ABOA_TEST_DATABASE_URL")
MIGRATION_TARGET = os.environ.get("ABOA_TEST_MIGRATION_TARGET", "head")
APP_ROLE = "aboa_test_app"
APP_ROLE_PASSWORD = "aboa_test_app_pw"  # noqa: S105 - throwaway test role


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if ADMIN_URL:
        return
    skip = pytest.mark.skip(reason="ABOA_TEST_DATABASE_URL not set")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


@dataclass(frozen=True)
class ProvisionedDatabase:
    owner_url: str
    app_url: str


@pytest.fixture(scope="session")
async def database() -> AsyncIterator[ProvisionedDatabase]:
    from aboa_common.db import migrate

    assert ADMIN_URL
    name = f"aboa_test_{uuid.uuid4().hex[:10]}"
    admin = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'CREATE DATABASE "{name}"'))
    owner_url = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    # alembic's env runs its own event loop, so run it in a worker thread.
    await asyncio.to_thread(migrate.upgrade, owner_url, MIGRATION_TARGET)
    owner = create_async_engine(owner_url, isolation_level="AUTOCOMMIT")
    async with owner.connect() as conn:
        # Roles are cluster-wide; DO blocks can't take bind parameters, and both values are
        # module constants.
        await conn.execute(
            text(
                "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = "
                f"'{APP_ROLE}') THEN CREATE ROLE {APP_ROLE} LOGIN PASSWORD "
                f"'{APP_ROLE_PASSWORD}'; END IF; END $$"
            )
        )
        await conn.execute(text(f"GRANT aboa_app TO {APP_ROLE}"))
        await conn.execute(text(f'GRANT CONNECT ON DATABASE "{name}" TO {APP_ROLE}'))
    await owner.dispose()
    app_url = (
        make_url(owner_url)
        .set(username=APP_ROLE, password=APP_ROLE_PASSWORD)
        .render_as_string(hide_password=False)
    )
    yield ProvisionedDatabase(owner_url=owner_url, app_url=app_url)
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    await admin.dispose()


@pytest.fixture(scope="session")
async def owner_engine(database: ProvisionedDatabase) -> AsyncIterator[AsyncEngine]:
    """Owner connection: bypasses RLS. Use only for arranging and inspecting test data."""
    engine = create_async_engine(database.owner_url)
    yield engine
    await engine.dispose()


@dataclass
class SeededTenant:
    id: uuid.UUID
    users: dict[str, uuid.UUID] = field(default_factory=dict)  # email -> user id

    def email(self, label: str) -> str:
        return f"{label}@{self.id.hex[:8]}.test"


TenantFactory = Callable[..., Awaitable[SeededTenant]]


@pytest.fixture
def make_tenant(owner_engine: AsyncEngine) -> TenantFactory:
    """Create a fresh tenant with users; ``make_tenant(admin=["admin"], rep=["rep"])``."""

    async def factory(**users: list[str]) -> SeededTenant:
        tenant = SeededTenant(id=uuid.uuid4())
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO tenants (id, name) VALUES (:id, :n)"),
                {"id": tenant.id, "n": f"tenant-{tenant.id.hex[:8]}"},
            )
            for label, roles in users.items():
                email = tenant.email(label)
                user_id = await conn.scalar(
                    text(
                        "INSERT INTO users (tenant_id, email, display_name, roles) "
                        "VALUES (:t, :e, :n, :r) RETURNING id"
                    ),
                    {"t": tenant.id, "e": email, "n": label, "r": roles},
                )
                tenant.users[email] = user_id
        return tenant

    return factory
