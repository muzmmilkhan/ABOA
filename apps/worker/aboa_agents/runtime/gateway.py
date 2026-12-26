"""Tool Gateway: the only path from an agent to a tool (LLD section 5.1).

For every call, in order:

1. **Permission**: tenant override, else the default matrix. Not permitted -> blocked + audited.
2. **Schema**: arguments are validated against the tool server's published JSON Schema.
3. **Policy**: YAML rules over the call's facts -> ALLOW / REQUIRE_APPROVAL / DENY.
4. **Invocation record**: get-or-create on a deterministic idempotency key
   ``sha256(workflow, step, tool, canonical args)``. A replay of a call that already succeeded
   returns the stored result without calling the tool again (no duplicate side effects).
5. **Approval**: if required and not yet approved, an approval is opened and
   :class:`ApprovalRequired` is raised (the node wrapper turns it into an interrupt).
6. **Call**: through the domain's circuit breaker, with a short-lived agent JWT and the same
   idempotency key, so the MCP server deduplicates too.
7. **Record**: outcome, latency and audit entry are written in one transaction.
"""

import hashlib
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import jsonschema
from opentelemetry import trace

from aboa_agents.runtime.breaker import CircuitBreaker
from aboa_agents.runtime.errors import (
    ApprovalRejected,
    ApprovalRequired,
    PolicyDenied,
    ToolArgumentsInvalid,
    ToolNotPermitted,
    TransientError,
)
from aboa_agents.runtime.redact import redact
from aboa_agents.runtime.store import AuditEntry, NewApproval, NewInvocation, RuntimeStore
from aboa_agents.runtime.transport import ToolTransport, tool_domain
from aboa_common.agent_identity import AgentTokenIssuer
from aboa_policy import (
    DecisionKind,
    PermissionMode,
    PolicyEngine,
    effective_mode,
    has_side_effect,
    scopes_for,
)

log = logging.getLogger(__name__)
tracer = trace.get_tracer("aboa.agents.gateway")

APPROVED_STATUSES = frozenset({"APPROVED", "EDITED"})
REJECTED_STATUSES = frozenset({"REJECTED", "EXPIRED", "CHANGES_REQUESTED"})


@dataclass(frozen=True)
class ToolCallContext:
    tenant_id: UUID
    workflow_id: UUID
    agent_id: str
    step_key: str
    step_id: UUID | None
    autonomy_level: int
    trace_id: str | None = None


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def idempotency_key(workflow_id: UUID, step_key: str, tool: str, args: Mapping[str, Any]) -> str:
    raw = f"{workflow_id}|{step_key}|{tool}|{canonical(args)}"
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class ToolGateway:
    store: RuntimeStore
    transport: ToolTransport
    issuer: AgentTokenIssuer
    policy: PolicyEngine = field(default_factory=PolicyEngine.default)
    breakers: dict[str, CircuitBreaker] = field(default_factory=dict)

    def breaker(self, domain: str) -> CircuitBreaker:
        if domain not in self.breakers:
            self.breakers[domain] = CircuitBreaker(domain)
        return self.breakers[domain]

    async def call(
        self,
        ctx: ToolCallContext,
        tool: str,
        args: dict[str, Any],
        *,
        facts: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        with tracer.start_as_current_span(
            "tool.call",
            attributes={"tool": tool, "agent": ctx.agent_id, "workflow_id": str(ctx.workflow_id)},
        ) as span:
            result = await self._call(ctx, tool, args, facts or {})
            span.set_attribute("tool.outcome", "ok")
            return result

    def _audit(self, ctx: ToolCallContext, action: str, tool: str, **details: Any) -> AuditEntry:
        return AuditEntry(
            actor_type="agent",
            actor_id=ctx.agent_id,
            action=action,
            resource_type="tool",
            resource_id=tool,
            details={"workflow_id": str(ctx.workflow_id), "step_key": ctx.step_key, **details},
            trace_id=ctx.trace_id,
        )

    async def _call(
        self, ctx: ToolCallContext, tool: str, args: dict[str, Any], facts: Mapping[str, Any]
    ) -> dict[str, Any]:
        overrides = await self.store.permission_overrides(ctx.tenant_id, ctx.agent_id)
        mode = effective_mode(ctx.agent_id, tool, overrides.get(tool))
        key = idempotency_key(ctx.workflow_id, ctx.step_key, tool, args)
        new = NewInvocation(
            tenant_id=ctx.tenant_id,
            workflow_id=ctx.workflow_id,
            step_id=ctx.step_id,
            agent_id=ctx.agent_id,
            tool=tool,
            idempotency_key=key,
            args_redacted=redact(args),
            decision="DENY" if mode == PermissionMode.DENY else "ALLOW",
        )

        # 1. Permission
        if mode == PermissionMode.DENY:
            inv = await self.store.get_or_create_invocation(new)
            await self.store.complete_invocation(
                ctx.tenant_id,
                inv.id,
                status="blocked",
                decision="DENY",
                audit=self._audit(ctx, "tool.denied", tool, reason="not_permitted"),
            )
            raise ToolNotPermitted(ctx.agent_id, tool)

        # 2. Schema
        schema = await self.transport.input_schema(tool)
        try:
            jsonschema.validate(args, schema)
        except jsonschema.ValidationError as exc:
            raise ToolArgumentsInvalid(f"{tool}: {exc.message}") from exc

        # 3. Policy
        side_effect = has_side_effect(tool)
        policy_facts = {
            **facts,
            "tool": tool,
            "tool.side_effect": side_effect,
            "args": args,
            "ctx": {
                "autonomy_level": ctx.autonomy_level,
                "agent_id": ctx.agent_id,
                "tenant_id": str(ctx.tenant_id),
                "workflow_id": str(ctx.workflow_id),
            },
        }
        decision = self.policy.evaluate(policy_facts)
        kind = decision.kind
        if mode == PermissionMode.APPROVAL and kind == DecisionKind.ALLOW:
            kind = DecisionKind.REQUIRE_APPROVAL
        reasons = decision.reasons or (
            ["permission requires approval"] if kind != DecisionKind.ALLOW else []
        )

        # 4. Invocation record (replay short-circuit)
        inv = await self.store.get_or_create_invocation(
            NewInvocation(**{**new.__dict__, "decision": kind.value})
        )
        if inv.status == "succeeded" and inv.result is not None:
            log.info("replayed tool call", extra={"tool": tool, "invocation_id": str(inv.id)})
            return inv.result

        if kind == DecisionKind.DENY:
            await self.store.complete_invocation(
                ctx.tenant_id,
                inv.id,
                status="blocked",
                decision=kind.value,
                audit=self._audit(
                    ctx,
                    "tool.denied",
                    tool,
                    reason="policy",
                    rules=decision.matched,
                    invocation_id=str(inv.id),
                ),
            )
            raise PolicyDenied(tool, reasons)

        # 5. Approval
        if kind == DecisionKind.REQUIRE_APPROVAL:
            status = await self.store.approval_status(ctx.tenant_id, inv.id)
            if status in REJECTED_STATUSES:
                raise ApprovalRejected(tool, status or "")
            if status not in APPROVED_STATUSES:
                approval_id = await self.store.ensure_approval(
                    NewApproval(
                        tenant_id=ctx.tenant_id,
                        workflow_id=ctx.workflow_id,
                        invocation_id=inv.id,
                        action_type=tool,
                        risk_reasons=reasons,
                        proposal={"tool": tool, "args": args},
                        context={
                            "agent_id": ctx.agent_id,
                            "step_key": ctx.step_key,
                            "rules": decision.matched,
                        },
                        required_role=decision.approver_role or "approver",
                    ),
                    audit=self._audit(
                        ctx, "approval.requested", tool, reasons=reasons, invocation_id=str(inv.id)
                    ),
                )
                raise ApprovalRequired(approval_id, inv.id, tool, reasons)

        # 6. Call
        token = self.issuer.mint(
            agent_id=ctx.agent_id,
            tenant_id=ctx.tenant_id,
            workflow_id=ctx.workflow_id,
            scopes=scopes_for(ctx.agent_id, {t: PermissionMode(m) for t, m in overrides.items()}),
        )
        breaker = self.breaker(tool_domain(tool))
        breaker.before_call()
        started = time.monotonic()
        try:
            result = await self.transport.call(tool, args, agent_token=token, idempotency_key=key)
        except TransientError:
            breaker.record_failure()
            raise  # invocation stays pending; the retry reuses the same key
        except Exception as exc:
            breaker.record_success()  # the server answered; the call itself failed
            await self.store.complete_invocation(
                ctx.tenant_id,
                inv.id,
                status="failed",
                decision=kind.value,
                result_redacted={"error": str(exc)[:500]},
                latency_ms=int((time.monotonic() - started) * 1000),
                audit=self._audit(
                    ctx, "tool.failed", tool, invocation_id=str(inv.id), error=str(exc)[:500]
                ),
            )
            raise
        breaker.record_success()

        # 7. Record
        latency = int((time.monotonic() - started) * 1000)
        await self.store.complete_invocation(
            ctx.tenant_id,
            inv.id,
            status="succeeded",
            decision=kind.value,
            result=result,
            result_redacted=redact(result),
            latency_ms=latency,
            audit=self._audit(
                ctx,
                "tool.call",
                tool,
                invocation_id=str(inv.id),
                latency_ms=latency,
                side_effect=side_effect,
            ),
        )
        return result
