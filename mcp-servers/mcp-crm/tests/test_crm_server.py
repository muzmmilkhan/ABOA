import uuid

from aboa_mcp_crm.server import MockCrmAdapter, build_server
from aboa_testing.mcp import call, test_kit


async def test_tools_are_listed_with_side_effect_annotations() -> None:
    from mcp.client import Client

    server = build_server(MockCrmAdapter(), test_kit())
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == {"crm.search", "crm.get", "crm.upsert", "crm.log_activity"}
    assert tools["crm.get"].annotations and tools["crm.get"].annotations.read_only_hint
    assert tools["crm.upsert"].annotations
    assert tools["crm.upsert"].annotations.read_only_hint is False


async def test_upsert_is_idempotent_and_tenant_partitioned() -> None:
    adapter = MockCrmAdapter()
    server = build_server(adapter, test_kit())
    t1, t2 = uuid.uuid4(), uuid.uuid4()
    args = {
        "entity": "contact",
        "match_on": {"email": "dana@northwind.example"},
        "fields": {"name": "Dana"},
    }
    first = await call(server, "crm.upsert", args, tenant_id=t1, key="k1")
    again = await call(server, "crm.upsert", args, tenant_id=t1, key="k1")
    assert not first.is_error
    assert first.structured_content == again.structured_content
    assert adapter.executions["upsert"] == 1
    record = first.structured_content["record"]  # type: ignore[index]
    assert record["created"] is True

    update = await call(
        server,
        "crm.upsert",
        {**args, "fields": {"title": "Head of Sales Ops"}},
        tenant_id=t1,
        key="k2",
    )
    assert update.structured_content["record"]["version"] == 2  # type: ignore[index]
    found = await call(
        server, "crm.search", {"entity": "contact", "query": "northwind"}, tenant_id=t1
    )
    assert len(found.structured_content["results"]) == 1  # type: ignore[index]
    other = await call(
        server, "crm.search", {"entity": "contact", "query": "northwind"}, tenant_id=t2
    )
    assert other.structured_content == {"results": []}
    got = await call(
        server, "crm.get", {"entity": "contact", "record_id": record["id"]}, tenant_id=t2
    )
    assert got.structured_content == {"record": None}

    act = await call(
        server,
        "crm.log_activity",
        {"record_id": record["id"], "kind": "email", "summary": "replied"},
        tenant_id=t1,
        key="a1",
    )
    assert act.structured_content["activity"]["record_id"] == record["id"]  # type: ignore[index]


async def test_schema_violation_is_an_error_result() -> None:
    server = build_server(MockCrmAdapter(), test_kit())
    bad = await call(
        server,
        "crm.upsert",
        {"entity": "planet", "match_on": {}, "fields": {}},
        tenant_id=uuid.uuid4(),
        key="k",
    )
    assert bad.is_error
