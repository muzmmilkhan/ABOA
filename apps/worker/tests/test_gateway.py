"""Tool Gateway behaviour (LLD section 5.1) against a fake transport."""

import uuid
from typing import Any

import pytest

from aboa_agents.runtime.errors import (
    ApprovalRejected,
    ApprovalRequired,
    CircuitOpen,
    PolicyDenied,
    ToolArgumentsInvalid,
    ToolCallFailed,
    ToolNotPermitted,
    TransientError,
    UnknownTool,
)
from aboa_agents.runtime.gateway import ToolCallContext, ToolGateway, idempotency_key
from aboa_agents.runtime.store import MemoryRuntimeStore
from aboa_common.agent_identity import AgentTokenIssuer
from aboa_testing.identity import test_keys

OPEN_SCHEMA: dict[str, Any] = {"type": "object"}


class FakeTransport:
    def __init__(self, schemas: dict[str, dict[str, Any]] | None = None) -> None:
        self.schemas = schemas or {}
        self.calls: list[tuple[str, dict[str, Any], str, str]] = []
        self.fail_with: Exception | None = None

    async def input_schema(self, tool: str) -> dict[str, Any]:
        if self.schemas and tool not in self.schemas:
            raise UnknownTool(tool)
        return self.schemas.get(tool, OPEN_SCHEMA)

    async def call(
        self, tool: str, args: dict[str, Any], *, agent_token: str, idempotency_key: str
    ) -> dict[str, Any]:
        self.calls.append((tool, args, agent_token, idempotency_key))
        if self.fail_with:
            raise self.fail_with
        return {"ok": True, "tool": tool, "email": "dana@northwind.example"}


@pytest.fixture
def store() -> MemoryRuntimeStore:
    return MemoryRuntimeStore()


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def gateway(store: MemoryRuntimeStore, transport: FakeTransport) -> ToolGateway:
    return ToolGateway(store, transport, AgentTokenIssuer(test_keys().private_pem))


def ctx(store: MemoryRuntimeStore, agent: str = "agent:crm", autonomy: int = 2) -> ToolCallContext:
    wf = store.add_workflow(autonomy_level=autonomy)
    return ToolCallContext(
        tenant_id=wf.tenant_id,
        workflow_id=wf.id,
        agent_id=agent,
        step_key="step",
        step_id=None,
        autonomy_level=autonomy,
    )


async def test_allowed_call_is_recorded_audited_and_carries_a_scoped_token(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store)
    result = await gateway.call(c, "crm.upsert", {"entity": "contact"})
    assert result["ok"]
    (_tool, _args, token, key) = transport.calls[0]
    assert key == idempotency_key(c.workflow_id, "step", "crm.upsert", {"entity": "contact"})
    claims = test_keys().verifier().verify(token, tool="crm.upsert")
    assert claims.agent_id == "agent:crm"
    assert claims.tenant_id == c.tenant_id
    assert claims.workflow_id == c.workflow_id
    assert "email.send" not in claims.scopes
    (inv,) = store.invocations.values()
    assert inv.status == "succeeded"
    assert inv.result == result
    assert inv.result_redacted and inv.result_redacted["email"] == "d***@northwind.example"
    assert store.actions(c.tenant_id) == ["tool.call"]


async def test_replay_returns_stored_result_without_calling_the_tool(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store)
    first = await gateway.call(c, "crm.upsert", {"entity": "contact"})
    second = await gateway.call(c, "crm.upsert", {"entity": "contact"})
    assert first == second
    assert len(transport.calls) == 1
    assert len(store.invocations) == 1
    await gateway.call(c, "crm.upsert", {"entity": "company"})  # different args, new call
    assert len(transport.calls) == 2


async def test_unpermitted_tool_is_blocked_and_audited(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store, agent="agent:knowledge")
    with pytest.raises(ToolNotPermitted):
        await gateway.call(c, "crm.upsert", {"entity": "contact"})
    assert transport.calls == []
    (inv,) = store.invocations.values()
    assert (inv.status, inv.decision) == ("blocked", "DENY")
    ((tenant, entry),) = store.audit_log
    assert tenant == c.tenant_id
    assert (entry.action, entry.actor_id, entry.resource_id) == (
        "tool.denied",
        "agent:knowledge",
        "crm.upsert",
    )
    assert entry.details["reason"] == "not_permitted"


async def test_tenant_override_can_revoke_and_grant(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store)
    store.overrides[(c.tenant_id, "agent:crm")] = {"crm.upsert": "deny", "kb.search": "allow"}
    with pytest.raises(ToolNotPermitted):
        await gateway.call(c, "crm.upsert", {})
    await gateway.call(c, "kb.search", {"query": "x"})
    token = transport.calls[0][2]
    assert test_keys().verifier().verify(token, tool="kb.search")


async def test_policy_deny_is_blocked_and_audited(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store)
    store.overrides[(c.tenant_id, "agent:crm")] = {"crm.delete": "allow"}
    with pytest.raises(PolicyDenied) as exc:
        await gateway.call(c, "crm.delete", {"id": "contact-1"})
    assert "never performed autonomously" in str(exc.value)
    assert transport.calls == []
    entry = store.audit_log[-1][1]
    assert entry.action == "tool.denied"
    assert entry.details["rules"] == ["RULE-04-no-destructive-crm"]


async def test_schema_is_enforced(store: MemoryRuntimeStore) -> None:
    transport = FakeTransport(
        {
            "crm.upsert": {
                "type": "object",
                "properties": {"entity": {"enum": ["contact"]}},
                "required": ["entity"],
            }
        }
    )
    gw = ToolGateway(store, transport, AgentTokenIssuer(test_keys().private_pem))
    c = ctx(store)
    with pytest.raises(ToolArgumentsInvalid):
        await gw.call(c, "crm.upsert", {"entity": "planet"})
    with pytest.raises(UnknownTool):
        await gw.call(c, "crm.get", {})
    assert transport.calls == []


async def test_approval_lifecycle(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store, agent="agent:email")  # email.send is "approval" in the default matrix
    with pytest.raises(ApprovalRequired) as first:
        await gateway.call(c, "email.send", {"draft_id": "d1"})
    with pytest.raises(ApprovalRequired) as again:
        await gateway.call(c, "email.send", {"draft_id": "d1"})
    assert first.value.approval_id == again.value.approval_id  # no duplicate approvals
    assert len(store.approvals) == 1
    approval = store.approvals[first.value.approval_id]
    assert approval.new.proposal == {"tool": "email.send", "args": {"draft_id": "d1"}}
    assert approval.new.risk_reasons == ["permission requires approval"]
    assert transport.calls == []
    assert store.actions(c.tenant_id) == ["approval.requested"]

    store.decide_approval(first.value.approval_id, "APPROVED")
    assert (await gateway.call(c, "email.send", {"draft_id": "d1"}))["ok"]
    assert len(transport.calls) == 1

    with pytest.raises(ApprovalRequired) as other:
        await gateway.call(c, "email.send", {"draft_id": "d2"})
    store.decide_approval(other.value.approval_id, "REJECTED")
    with pytest.raises(ApprovalRejected):
        await gateway.call(c, "email.send", {"draft_id": "d2"})


async def test_autonomy_level_1_requires_approval_for_side_effects(
    gateway: ToolGateway, store: MemoryRuntimeStore
) -> None:
    c = ctx(store, autonomy=1)
    with pytest.raises(ApprovalRequired) as exc:
        await gateway.call(c, "crm.upsert", {"entity": "contact"})
    assert exc.value.reasons == ["Autonomy level 1: every side-effecting action is approved"]
    assert (await gateway.call(c, "crm.get", {"entity": "contact", "record_id": "x"}))["ok"]


async def test_policy_sees_caller_facts(gateway: ToolGateway, store: MemoryRuntimeStore) -> None:
    c = ctx(store)
    with pytest.raises(PolicyDenied):
        await gateway.call(
            c, "crm.upsert", {"entity": "contact"}, facts={"customer": {"retention_expired": True}}
        )


async def test_tool_error_marks_invocation_failed(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store)
    transport.fail_with = ToolCallFailed("crm.upsert: boom")
    with pytest.raises(ToolCallFailed):
        await gateway.call(c, "crm.upsert", {"entity": "contact"})
    (inv,) = store.invocations.values()
    assert inv.status == "failed"
    assert store.actions(c.tenant_id) == ["tool.failed"]
    transport.fail_with = None  # an operator retry re-calls (failed calls do not replay)
    assert (await gateway.call(c, "crm.upsert", {"entity": "contact"}))["ok"]


async def test_transient_failures_open_the_circuit(
    gateway: ToolGateway, store: MemoryRuntimeStore, transport: FakeTransport
) -> None:
    c = ctx(store)
    transport.fail_with = TransientError("connection refused")
    for _ in range(5):
        with pytest.raises(TransientError):
            await gateway.call(c, "crm.upsert", {"n": uuid.uuid4().hex})
    with pytest.raises(CircuitOpen):
        await gateway.call(c, "crm.upsert", {"entity": "contact"})
    assert len(transport.calls) == 5
    (inv, *_) = store.invocations.values()
    assert inv.status == "pending"  # a transient failure leaves the call retryable
    # other domains are unaffected
    transport.fail_with = None
    kb = ctx(store, agent="agent:knowledge")
    assert (await gateway.call(kb, "kb.search", {"query": "x"}))["ok"]
