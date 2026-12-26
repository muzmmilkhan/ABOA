"""Runtime error taxonomy.

* ``TransientError`` subclasses are retried by the node's LangGraph ``RetryPolicy``.
* ``PermanentError`` subclasses fail the step; the runner parks the workflow in
  NEEDS_ATTENTION (Phase 3 adds supervisor re-planning).
* ``ApprovalRequired`` is control flow: the node wrapper turns it into a LangGraph interrupt.
* ``WorkflowHalted`` stops execution at a node boundary after an operator pause or cancel.
"""

from uuid import UUID


class RuntimeFailure(Exception):
    """Base class for runtime errors."""


class TransientError(RuntimeFailure):
    """Temporary failure (network, timeout, open circuit): safe to retry."""


class CircuitOpen(TransientError):
    def __init__(self, domain: str) -> None:
        super().__init__(f"circuit open for tool domain {domain!r}")
        self.domain = domain


class PermanentError(RuntimeFailure):
    """Retrying will not help without a change (input, permission, approval)."""


class UnknownTool(PermanentError):
    pass


class ToolArgumentsInvalid(PermanentError):
    pass


class ToolNotPermitted(PermanentError):
    def __init__(self, agent_id: str, tool: str) -> None:
        super().__init__(f"{agent_id} is not permitted to call {tool}")
        self.agent_id = agent_id
        self.tool = tool


class PolicyDenied(PermanentError):
    def __init__(self, tool: str, reasons: list[str]) -> None:
        super().__init__(f"policy denied {tool}: {'; '.join(reasons)}")
        self.tool = tool
        self.reasons = reasons


class ToolCallFailed(PermanentError):
    """The tool server returned an error result."""


class ApprovalRejected(PermanentError):
    def __init__(self, tool: str, approval_status: str) -> None:
        super().__init__(f"approval for {tool} was {approval_status}")
        self.tool = tool
        self.approval_status = approval_status


class BudgetExceeded(PermanentError):
    pass


class ApprovalRequired(RuntimeFailure):
    def __init__(
        self, approval_id: UUID, invocation_id: UUID, tool: str, reasons: list[str]
    ) -> None:
        super().__init__(f"approval required for {tool}")
        self.approval_id = approval_id
        self.invocation_id = invocation_id
        self.tool = tool
        self.reasons = reasons


class WorkflowHalted(RuntimeFailure):
    def __init__(self, status: str) -> None:
        super().__init__(f"workflow halted ({status})")
        self.status = status
