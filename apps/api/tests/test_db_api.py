"""API behaviour against a real database (RLS enforced via the non-owner app role)."""

import json
from collections.abc import AsyncIterator

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from aboa_api.main import create_app
from aboa_common.bus import streams
from aboa_common.bus.events import tenant_channel
from aboa_testing.fixtures import ProvisionedDatabase, SeededTenant, TenantFactory

from .conftest import ApiHarness, build_harness, make_settings

pytestmark = pytest.mark.db

SALES = {"type": "sales_inquiry", "trigger": {"source": "email", "message_id": "m-1"}}


@pytest.fixture
async def api(database: ProvisionedDatabase) -> AsyncIterator[ApiHarness]:
    async for h in build_harness(database.app_url):
        yield h


@pytest.fixture
async def org(make_tenant: TenantFactory) -> SeededTenant:
    return await make_tenant(
        admin=["admin"],
        rep=["rep"],
        rep2=["rep"],
        viewer=["viewer"],
        auditor=["security_auditor"],
    )


async def start(api: ApiHarness, email: str, **overrides: object) -> dict[str, object]:
    resp = await api.client.post(
        "/api/v1/workflows", json={**SALES, **overrides}, headers=api.auth(email)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()  # type: ignore[no-any-return]


async def test_dev_login_and_me(api: ApiHarness, org: SeededTenant) -> None:
    resp = await api.client.post("/api/v1/auth/dev-login", json={"email": org.email("rep")})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    me = await api.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["tenant_id"] == str(org.id)
    assert me.json()["roles"] == ["rep"]

    resp = await api.client.post("/api/v1/auth/dev-login", json={"email": "ghost@nowhere.test"})
    assert resp.status_code == 403


async def test_ready_with_database(api: ApiHarness) -> None:
    resp = await api.client.get("/api/v1/health/ready")
    assert resp.status_code == 200
    assert resp.json()["checks"] == {"database": "ok", "redis": "ok"}


async def test_start_workflow_records_audit_enqueues_and_notifies(
    api: ApiHarness, org: SeededTenant, owner_engine
) -> None:
    pubsub = api.redis.pubsub()
    await pubsub.subscribe(tenant_channel(org.id))
    await pubsub.get_message(timeout=0.1)

    wf = await start(api, org.email("rep"), autonomy_level=2)
    assert wf["status"] == "PENDING"
    assert wf["owner_user_id"] == str(org.users[org.email("rep")])

    entries = await api.redis.xrange(streams.WORKFLOW_TASKS)
    cmd = streams.TaskCommand.model_validate_json(entries[-1][1][b"data"])
    assert (cmd.cmd, str(cmd.workflow_id), cmd.tenant_id) == ("start", wf["id"], org.id)

    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
    assert msg and json.loads(msg["data"])["data"] == {"id": wf["id"], "status": "PENDING"}
    await pubsub.aclose()

    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT action, actor_id, details::text AS details FROM audit_log "
                    "WHERE resource_id = :r"
                ),
                {"r": wf["id"]},
            )
        ).one()
    assert row.action == "workflow.start"
    assert row.actor_id == f"user:{org.users[org.email('rep')]}"
    assert json.loads(row.details) == {"type": "sales_inquiry", "autonomy_level": 2}


async def test_rbac_on_start(api: ApiHarness, org: SeededTenant) -> None:
    resp = await api.client.post(
        "/api/v1/workflows", json=SALES, headers=api.auth(org.email("viewer"))
    )
    assert resp.status_code == 403
    assert "rep" in resp.json()["detail"]
    resp = await api.client.post(
        "/api/v1/workflows",
        json={**SALES, "autonomy_level": 9},
        headers=api.auth(org.email("rep")),
    )
    assert resp.status_code == 422


async def test_list_filters_and_cursor_pagination(api: ApiHarness, org: SeededTenant) -> None:
    ids = [(await start(api, org.email("rep")))["id"] for _ in range(5)]
    other = await start(api, org.email("rep2"))
    hdrs = api.auth(org.email("viewer"))

    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": "2", **({"cursor": cursor} if cursor else {})}
        page = (await api.client.get("/api/v1/workflows", params=params, headers=hdrs)).json()
        seen += [w["id"] for w in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == [other["id"], *reversed(ids)]  # newest first, no gaps or repeats

    owner = str(org.users[org.email("rep2")])
    page = (await api.client.get("/api/v1/workflows", params={"owner": owner}, headers=hdrs)).json()
    assert [w["id"] for w in page["items"]] == [other["id"]]

    page = (
        await api.client.get("/api/v1/workflows", params={"status": "COMPLETED"}, headers=hdrs)
    ).json()
    assert page["items"] == []


async def test_cross_tenant_access_is_not_found(
    api: ApiHarness, org: SeededTenant, make_tenant: TenantFactory
) -> None:
    wf = await start(api, org.email("rep"))
    intruder = await make_tenant(admin=["admin"])
    hdrs = api.auth(intruder.email("admin"))
    for path in (f"/api/v1/workflows/{wf['id']}", f"/api/v1/workflows/{wf['id']}/timeline"):
        assert (await api.client.get(path, headers=hdrs)).status_code == 404
    resp = await api.client.post(f"/api/v1/workflows/{wf['id']}:cancel", headers=hdrs)
    assert resp.status_code == 404
    listing = (await api.client.get("/api/v1/workflows", headers=hdrs)).json()
    assert listing["items"] == []


async def test_lifecycle_transitions(api: ApiHarness, org: SeededTenant) -> None:
    wf = await start(api, org.email("rep"))
    base = f"/api/v1/workflows/{wf['id']}"
    rep = api.auth(org.email("rep"))

    assert (await api.client.post(f"{base}:pause", headers=rep)).json()["status"] == "PAUSED"
    again = await api.client.post(f"{base}:pause", headers=rep)
    assert again.status_code == 409
    assert again.json()["current_status"] == "PAUSED"

    # Another rep cannot operate on someone else's workflow; an admin can.
    other = await api.client.post(f"{base}:resume", headers=api.auth(org.email("rep2")))
    assert other.status_code == 403
    resumed = await api.client.post(f"{base}:resume", headers=api.auth(org.email("admin")))
    assert resumed.json()["status"] == "RUNNING"

    cancelled = (await api.client.post(f"{base}:cancel", headers=rep)).json()
    assert cancelled["status"] == "CANCELLED" and cancelled["completed_at"]
    assert (await api.client.post(f"{base}:resume", headers=rep)).status_code == 409

    cmds = [
        streams.TaskCommand.model_validate_json(f[b"data"]).cmd
        for _, f in await api.redis.xrange(streams.WORKFLOW_TASKS)
    ]
    assert cmds[-4:] == ["start", "pause", "resume", "cancel"]


async def test_retry_step_requires_admin_and_needs_attention(
    api: ApiHarness, org: SeededTenant, owner_engine
) -> None:
    wf = await start(api, org.email("rep"))
    url = f"/api/v1/workflows/{wf['id']}:retry-step"
    body = {"step_key": "research_company"}
    assert (
        await api.client.post(url, json=body, headers=api.auth(org.email("rep")))
    ).status_code == 403
    admin = api.auth(org.email("admin"))
    assert (await api.client.post(url, json=body, headers=admin)).status_code == 409
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE workflows SET status = 'NEEDS_ATTENTION' WHERE id = :id"), {"id": wf["id"]}
        )
    resp = await api.client.post(url, json=body, headers=admin)
    assert resp.json()["status"] == "RETRYING"
    _, fields = (await api.redis.xrange(streams.WORKFLOW_TASKS))[-1]
    assert streams.TaskCommand.model_validate_json(fields[b"data"]).payload == body


async def test_detail_and_timeline(api: ApiHarness, org: SeededTenant, owner_engine) -> None:
    wf = await start(api, org.email("rep"))
    async with owner_engine.begin() as conn:
        step_id = await conn.scalar(
            text(
                "INSERT INTO workflow_steps (workflow_id, tenant_id, step_key, agent_id, status, "
                "started_at, finished_at) VALUES (:w, :t, 'understand_inquiry', 'agent:email', "
                "'succeeded', now() - interval '10 seconds', now()) RETURNING id"
            ),
            {"w": wf["id"], "t": org.id},
        )
        await conn.execute(
            text(
                "INSERT INTO agent_messages (workflow_id, tenant_id, correlation_id, sender, "
                "recipient, kind, intent, payload, created_at) VALUES (:w, :t, gen_random_uuid(), "
                "'agent:supervisor', 'agent:email', 'task', 'understand', '{}', "
                "now() - interval '11 seconds')"
            ),
            {"w": wf["id"], "t": org.id},
        )
        await conn.execute(
            text(
                "INSERT INTO tool_invocations (tenant_id, workflow_id, step_id, agent_id, "
                "tool_name, idempotency_key, args_redacted, decision, status) VALUES "
                "(:t, :w, :s, 'agent:email', 'email.get', 'k1', '{}', 'ALLOW', 'succeeded')"
            ),
            {"w": wf["id"], "t": org.id, "s": step_id},
        )
    hdrs = api.auth(org.email("viewer"))
    detail = (await api.client.get(f"/api/v1/workflows/{wf['id']}", headers=hdrs)).json()
    assert [s["step_key"] for s in detail["steps"]] == ["understand_inquiry"]
    assert detail["budget"]["max_steps"] == 60
    tl = (await api.client.get(f"/api/v1/workflows/{wf['id']}/timeline", headers=hdrs)).json()
    assert [e["kind"] for e in tl["entries"]] == ["message", "step", "tool_call"]


async def test_audit_endpoints(api: ApiHarness, org: SeededTenant, owner_engine) -> None:
    wf = await start(api, org.email("rep"))
    await api.client.post(f"/api/v1/workflows/{wf['id']}:pause", headers=api.auth(org.email("rep")))

    assert (
        await api.client.get("/api/v1/audit", headers=api.auth(org.email("rep")))
    ).status_code == 403
    auditor = api.auth(org.email("auditor"))
    page = (
        await api.client.get("/api/v1/audit", params={"resource_id": wf["id"]}, headers=auditor)
    ).json()
    assert [e["action"] for e in page["items"]] == ["workflow.pause", "workflow.start"]

    first = (await api.client.get("/api/v1/audit", params={"limit": 1}, headers=auditor)).json()
    assert first["next_cursor"] == first["items"][0]["id"]
    rest = (
        await api.client.get(
            "/api/v1/audit", params={"before_id": first["next_cursor"]}, headers=auditor
        )
    ).json()
    assert [e["action"] for e in rest["items"]] == ["workflow.start"]

    assert (await api.client.get("/api/v1/audit/verify", headers=auditor)).json()["ok"] is True
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE audit_log SET actor_id = 'user:someone-else' WHERE resource_id = :r"),
            {"r": wf["id"]},
        )
    verdict = (await api.client.get("/api/v1/audit/verify", headers=auditor)).json()
    assert verdict["ok"] is False


async def test_identity_binding_by_verified_email(
    database: ProvisionedDatabase, make_tenant: TenantFactory, owner_engine
) -> None:
    from aboa_api.auth.identity import resolve_principal
    from aboa_common.db import create_engine, create_sessionmaker

    t = await make_tenant(alice=["rep"])
    engine = create_engine(database.app_url)
    factory = create_sessionmaker(engine)
    try:
        claims = {"sub": "idp|alice", "email": t.email("alice"), "email_verified": True}
        p = await resolve_principal(factory, claims)
        assert p is not None and p.tenant_id == t.id
        # Bound: the same subject now resolves even without an email claim...
        assert await resolve_principal(factory, {"sub": "idp|alice"}) is not None
        # ...and a different subject can't hijack the bound account via the same email.
        assert await resolve_principal(factory, {**claims, "sub": "idp|mallory"}) is None
        # Unverified email is never used for binding.
        u = await make_tenant(bob=["rep"])
        unverified = {"sub": "idp|bob", "email": u.email("bob"), "email_verified": False}
        assert await resolve_principal(factory, unverified) is None
    finally:
        await engine.dispose()


async def test_ambiguous_email_across_tenants_is_not_bound(
    database: ProvisionedDatabase, make_tenant: TenantFactory, owner_engine
) -> None:
    from aboa_api.auth.identity import resolve_principal
    from aboa_common.db import create_engine, create_sessionmaker

    t1, t2 = await make_tenant(x=["rep"]), await make_tenant(x=["rep"])
    shared = "shared@ambiguous.test"
    async with owner_engine.begin() as conn:
        for t in (t1, t2):
            await conn.execute(
                text("UPDATE users SET email = :e WHERE tenant_id = :t"), {"e": shared, "t": t.id}
            )
    engine = create_engine(database.app_url)
    try:
        claims = {"sub": "idp|amb", "email": shared, "email_verified": True}
        assert await resolve_principal(create_sessionmaker(engine), claims) is None
    finally:
        await engine.dispose()


def test_websocket_streams_tenant_events(database: ProvisionedDatabase, org: SeededTenant) -> None:
    server = fakeredis.FakeServer()
    app = create_app(
        make_settings(database.app_url),
        redis_factory=lambda _s: fakeredis.FakeAsyncRedis(server=server),
        configure_telemetry=False,
    )
    token = app.state.verifier.issue_dev_token(org.email("viewer"))[0]
    publisher = fakeredis.FakeRedis(server=server)
    with TestClient(app) as client, client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"type": "auth", "token": token})
        assert ws.receive_json() == {"type": "ready", "tenant_id": str(org.id)}
        publisher.publish(tenant_channel("someone-else"), '{"type": "leak"}')
        publisher.publish(tenant_channel(org.id), '{"type": "workflow.updated"}')
        assert ws.receive_json() == {"type": "workflow.updated"}
