"""Tool catalogue and the default agent permission matrix (LLD section 5.3).

Tenants override individual cells in ``agent_permissions``; a missing cell means "not
permitted" (deny by default). Side-effect classification lives here, in the control plane,
and is never taken from a tool server's self-description.
"""

from enum import StrEnum
from typing import Final


class PermissionMode(StrEnum):
    ALLOW = "allow"
    APPROVAL = "approval"
    DENY = "deny"


# tool name -> has side effects (changes the outside world)
TOOLS: Final[dict[str, bool]] = {
    "email.get": False,
    "email.list": False,
    "email.draft": True,
    "email.send": True,
    "web.search": False,
    "web.fetch": False,
    "crm.search": False,
    "crm.get": False,
    "crm.upsert": True,
    "crm.log_activity": True,
    "crm.delete": True,
    "crm.merge": True,
    "kb.search": False,
    "cal.freebusy": False,
    "cal.propose_slots": False,
    "cal.create_event": True,
    "doc.render": False,
    "doc.store": True,
    "task.create": True,
    "timer.schedule": True,
    "gh.runs": False,
    "gh.logs": False,
    "tf.show_plan": False,
    "gh.dispatch": True,
    "tf.apply": True,
}

A, P = PermissionMode.ALLOW, PermissionMode.APPROVAL

DEFAULT_PERMISSIONS: Final[dict[str, dict[str, PermissionMode]]] = {
    "agent:supervisor": {"crm.search": A, "crm.get": A, "kb.search": A},
    "agent:email": {
        "email.get": A,
        "email.list": A,
        "email.draft": A,
        "email.send": P,
        "crm.search": A,
        "crm.get": A,
        "kb.search": A,
    },
    "agent:research": {"web.search": A, "web.fetch": A},
    "agent:crm": {"crm.search": A, "crm.get": A, "crm.upsert": A, "crm.log_activity": A},
    "agent:knowledge": {"kb.search": A},
    "agent:calendar": {"cal.freebusy": A, "cal.propose_slots": A, "cal.create_event": P},
    "agent:document": {"kb.search": A, "doc.render": A, "doc.store": A},
    "agent:followup": {
        "email.get": A,
        "email.list": A,
        "email.draft": A,
        "email.send": P,
        "crm.search": A,
        "crm.get": A,
        "crm.upsert": A,
        "crm.log_activity": A,
        "task.create": A,
        "timer.schedule": A,
    },
    "agent:deploy": {
        "kb.search": A,
        "doc.render": A,
        "doc.store": A,
        "gh.runs": A,
        "gh.logs": A,
        "tf.show_plan": A,
        "gh.dispatch": P,
    },
}


def has_side_effect(tool: str) -> bool:
    """Unknown tools are treated as side-effecting (fail safe)."""
    return TOOLS.get(tool, True)


def default_mode(agent_id: str, tool: str) -> PermissionMode:
    return DEFAULT_PERMISSIONS.get(agent_id, {}).get(tool, PermissionMode.DENY)


def effective_mode(
    agent_id: str, tool: str, override: PermissionMode | str | None = None
) -> PermissionMode:
    """Tenant override if present, else the default matrix."""
    if override is not None:
        return PermissionMode(override)
    return default_mode(agent_id, tool)


def scopes_for(agent_id: str, overrides: dict[str, PermissionMode] | None = None) -> list[str]:
    """Tools the agent may invoke at all (allow or approval): the agent-token scopes."""
    merged = dict(DEFAULT_PERMISSIONS.get(agent_id, {}))
    merged.update(overrides or {})
    return sorted(t for t, m in merged.items() if m != PermissionMode.DENY)
