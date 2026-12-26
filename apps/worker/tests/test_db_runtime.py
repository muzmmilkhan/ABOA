"""Runtime against real PostgreSQL (RLS as the app role) and the LangGraph Postgres saver.

Runs in CI (marker ``db``; needs ``ABOA_TEST_DATABASE_URL``). Same scenarios as the in-memory
suites, asserted through SQL, plus the chaos test with durable checkpoints.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import fakeredis
import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from aboa_agents.runtime import checkpointer as cp
from aboa_agents.runtime.pg_store import PostgresRuntimeStore
from aboa_agents.runtime.testing import LocalStack
from aboa_agents.runtime.transport import ToolTransport
from aboa_common import audit, timers
from aboa_common.bus import streams
from aboa_common.db.session import create_sessionmaker, tenant_session
from aboa_scheduler.pg_repository import PostgresTimerRepository
from aboa_testing.fixtures import ProvisionedDatabase, TenantFactory

pytestmark = pytest.mark.db


@pytest.fixture(scope="session")
async def app_engine(database: ProvisionedDatabase) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database.app_url)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def saver(database: ProvisionedDatabase) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    await cp.setup(database.owner_url)
    await cp.setup(database.owner_url)  # idempotent
    async with cp.open_checkpointer(database.app_url) as s:  # app role, not the owner
        yield s


@pytest.fixture
def pg_stack(app_engine: AsyncEngine, saver: BaseCheckpointSaver[Any]) -> LocalStack:
    return LocalStack(
        redis=fakeredis.FakeAsyncRedis(),
        store=PostgresRuntimeStore(create_sessionmaker(app_engine)),
        checkpointer=saver,
    )


async def new_workflow(
    owner: AsyncEngine, tenant_id: uuid.UUID, *, autonomy: int = 2, wf_type: str = "demo_inquiry"
) -> uuid.UUID:
    wf_id = uuid.uuid4()
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO workflows (id, tenant_id, type, autonomy_level, trigger, thread_id) "
                "VALUES (:id, :t, :ty, :a, CAST(:trig AS jsonb), :th)"
            ),
            {
                "id": wf_id,
                "t": tenant_id,
                "ty": wf_type,
                "a": autonomy,
                "trig": '{"message_id": "msg-demo-1"}',
                "th": f"wf-{wf_id}",
            },
        )
    return wf_id


async def rows(owner: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with owner.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


def start(
    wf_id: uuid.UUID, tenant_id: uuid.UUID, name: str = "start", **payload: Any
) -> streams.TaskCommand:
    return streams.TaskCommand(cmd=name, workflow_id=wf_id, tenant_id=tenant_id, payload=payload)  # type: ignore[arg-type]


async def test_demo_workflow_on_postgres(
    pg_stack: LocalStack, owner_engine: AsyncEngine, make_tenant: TenantFactory
) -> None:
    tenant = await make_tenant()
    wf_id = await new_workflow(owner_engine, tenant.id)
    await pg_stack.runner().execute(start(wf_id, tenant.id))

    (wf,) = await rows(
        owner_engine, "SELECT status, result, completed_at FROM workflows WHERE id = :i", i=wf_id
    )
    assert wf.status == "COMPLETED"
    assert wf.result["crm_record_id"] == "contact-1"
    assert wf.completed_at is not None
    steps = await rows(
        owner_engine,
        "SELECT step_key, attempt, status FROM workflow_steps WHERE workflow_id = :i "
        "ORDER BY started_at",
        i=wf_id,
    )
    assert [tuple(s) for s in steps] == [
        ("fetch_email", 1, "succeeded"),
        ("search_kb", 1, "succeeded"),
        ("update_crm", 1, "succeeded"),
    ]
    msgs = await rows(
        owner_engine,
        "SELECT kind FROM agent_messages WHERE workflow_id = :i ORDER BY created_at",
        i=wf_id,
    )
    assert [m.kind for m in msgs] == ["task", "result"] * 3
    invs = await rows(
        owner_engine,
        "SELECT tool_name, status, result IS NOT NULL AS has_result, result_redacted "
        "FROM tool_invocations "
        "WHERE workflow_id = :i ORDER BY created_at",
        i=wf_id,
    )
    assert [(r.tool_name, r.status, r.has_result) for r in invs] == [
        ("email.get", "succeeded", True),
        ("kb.search", "succeeded", True),
        ("crm.upsert", "succeeded", True),
    ]
    assert invs[0].result_redacted["message"]["body_text"] == "[redacted]"
    # Audit chain intact across runtime writes.
    async with create_sessionmaker(owner_engine)() as s:
        assert (await audit.verify_chain(s, tenant.id)).ok


async def test_store_is_tenant_isolated(
    pg_stack: LocalStack, owner_engine: AsyncEngine, make_tenant: TenantFactory
) -> None:
    a, b = await make_tenant(), await make_tenant()
    wf_id = await new_workflow(owner_engine, a.id)
    assert await pg_stack.store.get_workflow(a.id, wf_id) is not None
    assert await pg_stack.store.get_workflow(b.id, wf_id) is None


async def test_approval_flow_on_postgres(
    pg_stack: LocalStack, owner_engine: AsyncEngine, make_tenant: TenantFactory
) -> None:
    tenant = await make_tenant()
    wf_id = await new_workflow(owner_engine, tenant.id, autonomy=1)
    await pg_stack.runner().execute(start(wf_id, tenant.id))
    (wf,) = await rows(owner_engine, "SELECT status FROM workflows WHERE id = :i", i=wf_id)
    assert wf.status == "WAITING_APPROVAL"
    (approval,) = await rows(
        owner_engine,
        "SELECT id, status, action_type, required_role FROM approvals WHERE workflow_id = :i",
        i=wf_id,
    )
    assert (approval.status, approval.action_type, approval.required_role) == (
        "PENDING",
        "crm.upsert",
        "approver",
    )
    assert pg_stack.crm.executions["upsert"] == 0

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE approvals SET status = 'APPROVED' WHERE id = :i"), {"i": approval.id}
        )
    await pg_stack.runner().execute(start(wf_id, tenant.id, "resume", approval_id=str(approval.id)))
    (wf,) = await rows(owner_engine, "SELECT status FROM workflows WHERE id = :i", i=wf_id)
    assert wf.status == "COMPLETED"
    assert pg_stack.crm.executions["upsert"] == 1
    actions = await rows(
        owner_engine, "SELECT action FROM audit_log WHERE tenant_id = :t ORDER BY id", t=tenant.id
    )
    assert "approval.requested" in [r.action for r in actions]


async def test_unpermitted_call_is_blocked_and_audited_on_postgres(
    pg_stack: LocalStack, owner_engine: AsyncEngine, make_tenant: TenantFactory
) -> None:
    from aboa_agents.runtime.errors import ToolNotPermitted
    from aboa_agents.runtime.gateway import ToolCallContext

    tenant = await make_tenant()
    wf_id = await new_workflow(owner_engine, tenant.id)
    ctx = ToolCallContext(tenant.id, wf_id, "agent:knowledge", "rogue", None, 2)
    with pytest.raises(ToolNotPermitted):
        await pg_stack.gateway().call(
            ctx, "crm.upsert", {"entity": "contact", "match_on": {}, "fields": {}}
        )
    (inv,) = await rows(
        owner_engine,
        "SELECT status, decision FROM tool_invocations WHERE workflow_id = :i",
        i=wf_id,
    )
    assert (inv.status, inv.decision) == ("blocked", "DENY")
    (entry,) = await rows(
        owner_engine,
        "SELECT action, actor_id, details FROM audit_log WHERE tenant_id = :t",
        t=tenant.id,
    )
    assert (entry.action, entry.actor_id, entry.details["reason"]) == (
        "tool.denied",
        "agent:knowledge",
        "not_permitted",
    )


class WorkerKilled(BaseException):
    """Simulated process death (not KeyboardInterrupt: asyncio re-raises that into the loop)."""


class KillAfterUpsert:
    def __init__(self, inner: ToolTransport) -> None:
        self.inner, self.armed = inner, True

    async def input_schema(self, tool: str) -> dict[str, Any]:
        return await self.inner.input_schema(tool)

    async def call(self, tool: str, args: dict[str, Any], **kw: Any) -> dict[str, Any]:
        result = await self.inner.call(tool, args, **kw)
        if tool == "crm.upsert" and self.armed:
            self.armed = False
            raise WorkerKilled
        return result


async def test_chaos_worker_kill_on_postgres(
    pg_stack: LocalStack, owner_engine: AsyncEngine, make_tenant: TenantFactory
) -> None:
    tenant = await make_tenant()
    wf_id = await new_workflow(owner_engine, tenant.id)
    await streams.enqueue(pg_stack.redis, start(wf_id, tenant.id))
    doomed = pg_stack.worker(
        "a", pg_stack.runner(transport=KillAfterUpsert(pg_stack.transport())), reclaim_idle_ms=0
    )
    await doomed.setup()
    with pytest.raises(WorkerKilled):
        await doomed.poll(block_ms=None)
    (inv,) = await rows(
        owner_engine,
        "SELECT status FROM tool_invocations WHERE workflow_id = :i AND tool_name = 'crm.upsert'",
        i=wf_id,
    )
    assert inv.status == "pending"

    survivor = pg_stack.worker("b", reclaim_idle_ms=0)
    await asyncio.sleep(0.01)
    assert await survivor.poll(block_ms=None, force_reclaim=True) == 1
    (wf,) = await rows(owner_engine, "SELECT status FROM workflows WHERE id = :i", i=wf_id)
    assert wf.status == "COMPLETED"
    assert pg_stack.crm.executions["upsert"] == 1
    steps = await rows(
        owner_engine,
        "SELECT step_key, attempt, status FROM workflow_steps WHERE workflow_id = :i "
        "ORDER BY step_key, attempt",
        i=wf_id,
    )
    assert [tuple(s) for s in steps] == [
        ("fetch_email", 1, "succeeded"),
        ("search_kb", 1, "succeeded"),
        ("update_crm", 1, "running"),
        ("update_crm", 2, "succeeded"),
    ]


async def test_timer_repository(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, make_tenant: TenantFactory
) -> None:
    tenant = await make_tenant()
    wf_id = await new_workflow(owner_engine, tenant.id)
    sessions = create_sessionmaker(app_engine)
    async with tenant_session(sessions, tenant.id) as s:
        ref = await timers.schedule(
            s,
            tenant_id=tenant.id,
            workflow_id=wf_id,
            kind="followup",
            due_at=datetime.now(UTC) + timedelta(days=2),
            payload={"n": 1},
        )
        await s.commit()
    repo = PostgresTimerRepository(sessions)
    assert ref.id in {t.id for t in await repo.scheduled()}
    assert await repo.mark_fired(ref) is True
    assert await repo.mark_fired(ref) is False
    assert await repo.timer_status(tenant.id, ref.id) == "fired"
    assert ref.id not in {t.id for t in await repo.scheduled()}

    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE workflows SET status = 'RUNNING', "
                "updated_at = now() - interval '1 hour' WHERE id = :i"
            ),
            {"i": wf_id},
        )
    stalled = {w.workflow_id for w in await repo.stalled_workflows(600)}
    assert wf_id in stalled

    async with tenant_session(sessions, tenant.id) as s:
        other = await timers.schedule(
            s, tenant_id=tenant.id, workflow_id=wf_id, kind="sla", due_at=datetime.now(UTC)
        )
        await s.commit()
    async with tenant_session(sessions, tenant.id) as s:
        assert await timers.cancel(s, fakeredis.FakeAsyncRedis(), other.id) is True
    assert await repo.timer_status(tenant.id, other.id) == "cancelled"
