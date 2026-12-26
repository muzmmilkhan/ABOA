"""Workflow status values and operator lifecycle transitions (HLD section 6.1)."""

from enum import StrEnum


class WorkflowStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_EVENT = "WAITING_EVENT"
    RETRYING = "RETRYING"
    PAUSED = "PAUSED"
    NEEDS_ATTENTION = "NEEDS_ATTENTION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL = frozenset({WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED})
ACTIVE = frozenset(set(WorkflowStatus) - TERMINAL)

# Operator actions -> (allowed source states, resulting state).
# Resume hands control back to the runtime, which reloads the checkpoint and re-derives the
# precise state (e.g. back to WAITING_EVENT if it was parked on a timer).
OPERATOR_TRANSITIONS: dict[str, tuple[frozenset[WorkflowStatus], WorkflowStatus]] = {
    "pause": (ACTIVE - {WorkflowStatus.PAUSED}, WorkflowStatus.PAUSED),
    "resume": (
        frozenset({WorkflowStatus.PAUSED, WorkflowStatus.NEEDS_ATTENTION}),
        WorkflowStatus.RUNNING,
    ),
    "cancel": (ACTIVE, WorkflowStatus.CANCELLED),
    # FAILED is terminal; recoverable failures park in NEEDS_ATTENTION (HLD section 6.1).
    "retry_step": (frozenset({WorkflowStatus.NEEDS_ATTENTION}), WorkflowStatus.RETRYING),
}
