"""Agent-to-agent message envelopes (HLD section 4.3).

Every delegation (``task``), answer (``result``), question (``query``) and notification
(``event``) between agents is an envelope persisted to ``agent_messages``, giving a replayable,
auditable conversation log per workflow.
"""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

EnvelopeKind = Literal["task", "result", "query", "event"]


class AgentEnvelope(BaseModel):
    id: UUID = Field(default_factory=uuid.uuid4)
    workflow_id: UUID
    tenant_id: UUID
    correlation_id: UUID
    sender: str
    recipient: str
    kind: EnvelopeKind
    intent: str
    payload: dict[str, Any] = Field(default_factory=dict)
    trace_context: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def trace_id(self) -> str | None:
        return self.trace_context.get("trace_id")

    def reply(self, kind: EnvelopeKind, payload: dict[str, Any]) -> "AgentEnvelope":
        """A response in the same conversation (same correlation id, sender/recipient swapped)."""
        return AgentEnvelope(
            workflow_id=self.workflow_id,
            tenant_id=self.tenant_id,
            correlation_id=self.correlation_id,
            sender=self.recipient,
            recipient=self.sender,
            kind=kind,
            intent=self.intent,
            payload=payload,
            trace_context=self.trace_context,
        )


def task(
    *,
    workflow_id: UUID,
    tenant_id: UUID,
    sender: str,
    recipient: str,
    intent: str,
    payload: dict[str, Any] | None = None,
    trace_context: dict[str, str] | None = None,
) -> AgentEnvelope:
    return AgentEnvelope(
        workflow_id=workflow_id,
        tenant_id=tenant_id,
        correlation_id=uuid.uuid4(),
        sender=sender,
        recipient=recipient,
        kind="task",
        intent=intent,
        payload=payload or {},
        trace_context=trace_context or {},
    )
