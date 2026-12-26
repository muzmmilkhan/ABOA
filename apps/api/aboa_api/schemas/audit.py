from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AuditEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_type: str
    actor_id: str
    action: str
    resource_type: str
    resource_id: str | None
    details: dict[str, Any]
    approval_id: UUID | None
    trace_id: str | None
    hash: str
    created_at: datetime


class AuditPage(BaseModel):
    items: list[AuditEntry]
    next_cursor: int | None


class ChainStatus(BaseModel):
    ok: bool
    checked: int
    first_invalid_id: int | None
