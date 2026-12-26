from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from aboa_common.workflow_states import WorkflowStatus

# demo_inquiry: Phase 2 runtime demo (3 tool calls, no LLM); sales_inquiry runs from Phase 3.
WorkflowType = Literal["sales_inquiry", "deployment_review", "demo_inquiry"]


class StartWorkflowRequest(BaseModel):
    type: WorkflowType
    trigger: dict[str, Any]
    customer_id: UUID | None = None
    autonomy_level: int = Field(1, ge=0, le=3)


class RetryStepRequest(BaseModel):
    step_key: str = Field(min_length=1, max_length=200)


class WorkflowSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    type: str
    status: WorkflowStatus
    autonomy_level: int
    customer_id: UUID | None
    owner_user_id: UUID | None
    trigger: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class WorkflowStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    step_key: str
    agent_id: str
    status: str
    attempt: int
    error: str | None
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal
    started_at: datetime | None
    finished_at: datetime | None


class WorkflowDetail(WorkflowSummary):
    plan: dict[str, Any] | None
    result: dict[str, Any] | None
    budget: dict[str, Any]
    usage: dict[str, Any]
    error: str | None
    steps: list[WorkflowStepOut]


class WorkflowPage(BaseModel):
    items: list[WorkflowSummary]
    next_cursor: str | None


class TimelineEntry(BaseModel):
    at: datetime
    kind: Literal["step", "message", "tool_call"]
    agent: str
    title: str
    status: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class Timeline(BaseModel):
    workflow_id: UUID
    entries: list[TimelineEntry]
