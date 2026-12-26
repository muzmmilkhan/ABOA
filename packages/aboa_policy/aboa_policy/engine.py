"""Declarative policy evaluation for tool calls (LLD section 5.2).

The engine is pure and deterministic: given the same facts it always returns the same decision,
so every gateway decision can be replayed and audited.
"""

from collections.abc import Mapping, Sequence
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

_MISSING = object()
_OPERATORS = frozenset({"in", "not_in", "any_of", "gte", "lte", "gt", "lt", "eq", "ne", "exists"})


class DecisionKind(StrEnum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    when: dict[str, Any]
    unless: dict[str, Any] = Field(default_factory=dict)
    then: DecisionKind
    reason: str = ""
    approver_role: str | None = None

    @field_validator("when", "unless")
    @classmethod
    def _check_operators(cls, conds: dict[str, Any]) -> dict[str, Any]:
        for key, expected in conds.items():
            if isinstance(expected, Mapping):
                unknown = set(expected) - _OPERATORS
                if unknown or len(expected) != 1:
                    raise ValueError(f"condition {key!r}: exactly one operator of {_OPERATORS}")
        return conds


class Decision(BaseModel):
    kind: DecisionKind
    matched: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    approver_role: str | None = None


def resolve(facts: Mapping[str, Any], path: str) -> Any:
    """Look up a dotted path. An exact flat key wins (e.g. ``tool.side_effect``)."""
    if path in facts:
        return facts[path]
    node: Any = facts
    for part in path.split("."):
        if isinstance(node, Mapping) and part in node:
            node = node[part]
        else:
            return _MISSING
    return node


def _compare(actual: Any, expected: Any) -> bool:
    if not isinstance(expected, Mapping):
        return actual is not _MISSING and bool(actual == expected)
    ((op, operand),) = expected.items()
    if op == "exists":
        return (actual is not _MISSING) == bool(operand)
    if actual is _MISSING:
        return False
    try:
        match op:
            case "eq":
                return bool(actual == operand)
            case "ne":
                return bool(actual != operand)
            case "in":
                return actual in operand
            case "not_in":
                return actual not in operand
            case "any_of":
                values = (
                    actual
                    if isinstance(actual, Sequence) and not isinstance(actual, str)
                    else [actual]
                )
                return any(v in operand for v in values)
            case "gte":
                return bool(actual >= operand)
            case "lte":
                return bool(actual <= operand)
            case "gt":
                return bool(actual > operand)
            case "lt":
                return bool(actual < operand)
    except TypeError:  # e.g. comparing str to int: a type mismatch never matches
        return False
    return False  # pragma: no cover - operators are validated on load


def _all_match(conds: Mapping[str, Any], facts: Mapping[str, Any]) -> bool:
    return all(_compare(resolve(facts, k), v) for k, v in conds.items())


class PolicyEngine:
    def __init__(self, rules: Sequence[Rule]) -> None:
        ids = [r.id for r in rules]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate rule ids")
        self.rules = list(rules)

    @classmethod
    def from_yaml(cls, source: str | Path) -> "PolicyEngine":
        text = Path(source).read_text() if isinstance(source, Path) else source
        data = yaml.safe_load(text) or []
        if not isinstance(data, list):
            raise ValueError("policy file must be a list of rules")
        return cls([Rule.model_validate(r) for r in data])

    @classmethod
    def default(cls) -> "PolicyEngine":
        return cls.from_yaml(resources.files("aboa_policy").joinpath("rules.yaml").read_text())

    def evaluate(self, facts: Mapping[str, Any]) -> Decision:
        hits = [
            r
            for r in self.rules
            if _all_match(r.when, facts) and not (r.unless and _all_match(r.unless, facts))
        ]
        for kind in (DecisionKind.DENY, DecisionKind.REQUIRE_APPROVAL):
            chosen = [r for r in hits if r.then == kind]
            if chosen:
                role = next((r.approver_role for r in chosen if r.approver_role), None)
                return Decision(
                    kind=kind,
                    matched=[r.id for r in chosen],
                    reasons=[r.reason or r.id for r in chosen],
                    approver_role=role,
                )
        return Decision(kind=DecisionKind.ALLOW)
