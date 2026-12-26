"""Declarative tool-call policy rules, evaluator, and default permission matrix."""

from aboa_policy.engine import Decision, DecisionKind, PolicyEngine, Rule
from aboa_policy.permissions import (
    DEFAULT_PERMISSIONS,
    TOOLS,
    PermissionMode,
    default_mode,
    effective_mode,
    has_side_effect,
    scopes_for,
)

__version__ = "0.1.0"

__all__ = [
    "DEFAULT_PERMISSIONS",
    "TOOLS",
    "Decision",
    "DecisionKind",
    "PermissionMode",
    "PolicyEngine",
    "Rule",
    "default_mode",
    "effective_mode",
    "has_side_effect",
    "scopes_for",
]
