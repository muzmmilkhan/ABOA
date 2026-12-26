import uuid

from aboa_mcp_knowledge.server import MockKnowledgeAdapter, build_server
from aboa_testing.mcp import call, test_kit


async def test_search_ranks_by_overlap() -> None:
    server = build_server(MockKnowledgeAdapter(), test_kit())
    r = await call(
        server, "kb.search", {"query": "HubSpot integrations", "k": 3}, tenant_id=uuid.uuid4()
    )
    chunks = r.structured_content["chunks"]  # type: ignore[index]
    assert chunks[0]["chunk_id"] == "placeholder-1"
    empty = await call(server, "kb.search", {"query": "zzz"}, tenant_id=uuid.uuid4())
    assert empty.structured_content == {"chunks": []}


async def test_token_scope_is_checked() -> None:
    server = build_server(MockKnowledgeAdapter(), test_kit())
    r = await call(server, "kb.search", {"query": "x"}, tenant_id=uuid.uuid4(), scopes=["crm.get"])
    assert r.is_error
