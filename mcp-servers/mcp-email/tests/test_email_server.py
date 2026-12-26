import uuid

from aboa_mcp_email.server import MockEmailAdapter, build_server
from aboa_testing.mcp import call, test_kit


async def test_read_draft_send_flow() -> None:
    adapter = MockEmailAdapter()
    server = build_server(adapter, test_kit())
    tenant = uuid.uuid4()
    msg = await call(server, "email.get", {"message_id": "msg-demo-1"}, tenant_id=tenant)
    assert msg.structured_content["message"]["from"]["email"] == "dana@northwind.example"  # type: ignore[index]
    listed = await call(server, "email.list", {"query": "Q1"}, tenant_id=tenant)
    assert [m["id"] for m in listed.structured_content["messages"]] == ["msg-demo-2"]  # type: ignore[index]

    draft = await call(
        server,
        "email.draft",
        {"to": ["dana@northwind.example"], "subject": "Re: hi", "body_text": "Thanks"},
        tenant_id=tenant,
        key="d1",
    )
    draft_id = draft.structured_content["draft"]["id"]  # type: ignore[index]
    sent = await call(server, "email.send", {"draft_id": draft_id}, tenant_id=tenant, key="s1")
    replay = await call(server, "email.send", {"draft_id": draft_id}, tenant_id=tenant, key="s1")
    assert sent.structured_content == replay.structured_content
    assert adapter.executions["send"] == 1
    assert len(adapter.sent[tenant]) == 1

    second_send = await call(
        server, "email.send", {"draft_id": draft_id}, tenant_id=tenant, key="s2"
    )
    assert second_send.is_error  # draft already consumed


async def test_missing_message_is_an_error() -> None:
    server = build_server(MockEmailAdapter(), test_kit())
    r = await call(server, "email.get", {"message_id": "nope"}, tenant_id=uuid.uuid4())
    assert r.is_error
