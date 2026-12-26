"""Policy suite: one or more cases per business rule (BRD section 4, LLD section 5.2)."""

from typing import Any

import pytest

from aboa_policy import (
    DEFAULT_PERMISSIONS,
    TOOLS,
    DecisionKind,
    PermissionMode,
    PolicyEngine,
    effective_mode,
    has_side_effect,
    scopes_for,
)

ALLOW, APPROVE, DENY = DecisionKind.ALLOW, DecisionKind.REQUIRE_APPROVAL, DecisionKind.DENY


@pytest.fixture(scope="module")
def engine() -> PolicyEngine:
    return PolicyEngine.default()


def facts(tool: str, *, autonomy: int = 2, **extra: Any) -> dict[str, Any]:
    return {
        "tool": tool,
        "tool.side_effect": has_side_effect(tool),
        "ctx": {"autonomy_level": autonomy, "agent_id": "agent:email"},
        "args": {},
        **extra,
    }


CASES: list[tuple[str, dict[str, Any], DecisionKind, str | None]] = [
    # RULE-01: first email to a new external contact needs approval until autonomy L3.
    (
        "rule01_new_contact",
        facts("email.send", args={"recipient": {"is_new_contact": True}}),
        APPROVE,
        "RULE-01-new-external-contact",
    ),
    (
        "rule01_known_contact",
        facts("email.send", args={"recipient": {"is_new_contact": False}}),
        ALLOW,
        None,
    ),
    (
        "rule01_lifted_at_L3",
        facts("email.send", autonomy=3, args={"recipient": {"is_new_contact": True}}),
        ALLOW,
        None,
    ),
    # RULE-02: commercial terms always need approval, even at L3.
    (
        "rule02_pricing",
        facts("email.send", autonomy=3, draft={"flags": ["pricing"]}),
        APPROVE,
        "RULE-02-commercial-terms",
    ),
    (
        "rule02_contract_among_others",
        facts("email.send", draft={"flags": ["tone", "contract"]}),
        APPROVE,
        "RULE-02-commercial-terms",
    ),
    ("rule02_no_flags", facts("email.send", draft={"flags": []}), ALLOW, None),
    # RULE-03: polite declines need approval.
    (
        "rule03_decline",
        facts("email.send", state={"qualification": {"route": "decline"}}),
        APPROVE,
        "RULE-03-decline",
    ),
    (
        "rule03_ae_route",
        facts("email.send", state={"qualification": {"route": "ae"}}),
        ALLOW,
        None,
    ),
    # RULE-04: destructive CRM operations are denied at any autonomy.
    ("rule04_delete", facts("crm.delete", autonomy=3), DENY, "RULE-04-no-destructive-crm"),
    ("rule04_merge", facts("crm.merge"), DENY, "RULE-04-no-destructive-crm"),
    ("rule04_upsert_ok", facts("crm.upsert"), ALLOW, None),
    # RULE-05: no bookings outside working hours.
    (
        "rule05_outside_hours",
        facts("cal.create_event", args={"within_working_hours": False}),
        DENY,
        "RULE-05-calendar-hours",
    ),
    (
        "rule05_inside_hours",
        facts("cal.create_event", args={"within_working_hours": True}),
        ALLOW,
        None,
    ),
    # RULE-06: opted-out contacts get no further outreach.
    ("rule06_send", facts("email.send", customer={"opted_out": True}), DENY, "RULE-06-opt-out"),
    ("rule06_task", facts("task.create", customer={"opted_out": True}), DENY, "RULE-06-opt-out"),
    ("rule06_not_opted_out", facts("task.create", customer={"opted_out": False}), ALLOW, None),
    # RULE-07: no further processing of customer data past retention.
    (
        "rule07_retention_expired",
        facts("crm.upsert", customer={"retention_expired": True}),
        DENY,
        "RULE-07-retention-expired",
    ),
    (
        "rule07_reads_still_allowed",
        facts("crm.get", customer={"retention_expired": True}),
        ALLOW,
        None,
    ),
    # RULE-08: prod deploys and destroy/replace plans need a named approver.
    (
        "rule08_prod",
        facts("gh.dispatch", autonomy=3, args={"environment": "prod"}),
        APPROVE,
        "RULE-08-prod-deploy",
    ),
    ("rule08_staging", facts("gh.dispatch", args={"environment": "staging"}), ALLOW, None),
    (
        "rule08_destroy",
        facts("tf.apply", autonomy=3, args={"plan": {"destroys_or_replaces": True}}),
        APPROVE,
        "RULE-08-infra-destroy",
    ),
    # Autonomy L1: every side effect is approved; reads are not.
    ("L1_side_effect", facts("crm.upsert", autonomy=1), APPROVE, "autonomy-L1-default"),
    ("L0_side_effect", facts("email.draft", autonomy=0), APPROVE, "autonomy-L1-default"),
    ("L1_read", facts("kb.search", autonomy=1), ALLOW, None),
]


@pytest.mark.parametrize(("case", "inputs", "expected", "rule"), CASES, ids=[c[0] for c in CASES])
def test_business_rules(
    engine: PolicyEngine,
    case: str,
    inputs: dict[str, Any],
    expected: DecisionKind,
    rule: str | None,
) -> None:
    decision = engine.evaluate(inputs)
    assert decision.kind == expected, case
    if rule:
        assert rule in decision.matched
        assert decision.reasons
    else:
        assert decision.matched == []


def test_every_business_rule_has_a_case() -> None:
    covered = {r for *_, r in CASES if r}
    for n in range(1, 9):
        assert any(r.startswith(f"RULE-0{n}") for r in covered), f"RULE-0{n} untested"


def test_deny_wins_over_approval(engine: PolicyEngine) -> None:
    d = engine.evaluate(
        facts(
            "email.send",
            autonomy=1,
            args={"recipient": {"is_new_contact": True}},
            customer={"opted_out": True},
        )
    )
    assert d.kind == DENY
    assert d.matched == ["RULE-06-opt-out"]


def test_approval_reasons_accumulate_and_role_is_reported(engine: PolicyEngine) -> None:
    d = engine.evaluate(
        facts(
            "email.send",
            args={"recipient": {"is_new_contact": True}},
            draft={"flags": ["discount"]},
        )
    )
    assert d.kind == APPROVE
    assert set(d.matched) == {"RULE-01-new-external-contact", "RULE-02-commercial-terms"}
    assert d.approver_role == "approver"


def test_missing_facts_never_match(engine: PolicyEngine) -> None:
    # No recipient info: RULE-01 cannot fire, and a missing autonomy never satisfies `unless`.
    assert engine.evaluate({"tool": "email.send", "tool.side_effect": True}).kind == ALLOW


def test_operators_and_type_mismatch() -> None:
    engine = PolicyEngine.from_yaml(
        """
- id: r-ne
  when: { tool: x, "args.a": { ne: 1 } }
  then: DENY
- id: r-gt-lt
  when: { tool: y, "args.n": { gt: 1 }, "args.m": { lt: 5 } }
  then: DENY
- id: r-not-in-exists
  when: { tool: z, "args.k": { not_in: [a] }, "args.e": { exists: false } }
  then: DENY
- id: r-eq
  when: { tool: w, "args.s": { eq: hi } }
  then: DENY
"""
    )
    assert engine.evaluate({"tool": "x", "args": {"a": 2}}).kind == DENY
    assert engine.evaluate({"tool": "x", "args": {"a": 1}}).kind == ALLOW
    assert engine.evaluate({"tool": "y", "args": {"n": 2, "m": 4}}).kind == DENY
    assert engine.evaluate({"tool": "y", "args": {"n": "2", "m": 4}}).kind == ALLOW
    assert engine.evaluate({"tool": "z", "args": {"k": "b"}}).kind == DENY
    assert engine.evaluate({"tool": "z", "args": {"k": "b", "e": 1}}).kind == ALLOW
    assert engine.evaluate({"tool": "w", "args": {"s": "hi"}}).kind == DENY


@pytest.mark.parametrize(
    "bad",
    [
        "- {id: a, when: {tool: {regex: x}}, then: DENY}",
        "- {id: a, when: {tool: {in: [x], eq: y}}, then: DENY}",
        "- {id: a, when: {tool: x}, then: MAYBE}",
        "- {id: a, when: {tool: x}, then: DENY}\n- {id: a, when: {tool: y}, then: DENY}",
        "{id: a}",
    ],
)
def test_invalid_policy_files_are_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        PolicyEngine.from_yaml(bad)


def test_permission_matrix() -> None:
    assert effective_mode("agent:email", "email.send") == PermissionMode.APPROVAL
    assert effective_mode("agent:knowledge", "crm.upsert") == PermissionMode.DENY
    assert effective_mode("agent:unknown", "kb.search") == PermissionMode.DENY
    assert effective_mode("agent:knowledge", "crm.upsert", "allow") == PermissionMode.ALLOW
    assert effective_mode("agent:crm", "crm.upsert", PermissionMode.DENY) == PermissionMode.DENY
    assert scopes_for("agent:knowledge") == ["kb.search"]
    assert "crm.upsert" not in scopes_for("agent:crm", {"crm.upsert": PermissionMode.DENY})
    assert has_side_effect("tool.unknown") is True
    # Every tool in the matrix is in the catalogue, and no agent may delete or merge CRM data.
    for agent, cells in DEFAULT_PERMISSIONS.items():
        assert set(cells) <= set(TOOLS), agent
        assert "crm.delete" not in cells
        assert "crm.merge" not in cells
