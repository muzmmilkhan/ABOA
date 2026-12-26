import uuid

from aboa_agents import a2a
from aboa_agents.runtime.breaker import CircuitBreaker
from aboa_agents.runtime.errors import CircuitOpen
from aboa_agents.runtime.redact import redact


def test_redaction() -> None:
    out = redact(
        {
            "to": ["dana@northwind.example"],
            "body_text": "secret plan",
            "nested": {"Token": "abc", "note": "x" * 600},
            "n": 3,
        }
    )
    assert out["to"] == ["d***@northwind.example"]
    assert out["body_text"] == "[redacted]"
    assert out["nested"]["Token"] == "[redacted]"
    assert len(out["nested"]["note"]) == 501
    assert out["n"] == 3


def test_circuit_breaker_states() -> None:
    now = [0.0]
    b = CircuitBreaker(
        "crm", failure_threshold=2, window_seconds=10, cooldown_seconds=30, clock=lambda: now[0]
    )
    b.before_call()
    b.record_failure()
    now[0] = 20.0  # first failure falls out of the window
    b.record_failure()
    assert b.state == "closed"
    b.record_failure()
    assert b.state == "open"
    try:
        b.before_call()
        raise AssertionError("expected CircuitOpen")
    except CircuitOpen as exc:
        assert exc.domain == "crm"
    now[0] = 55.0
    assert b.state == "half_open"
    b.before_call()  # the single trial call
    try:
        b.before_call()
        raise AssertionError("only one trial call while half-open")
    except CircuitOpen:
        pass
    b.record_failure()  # trial failed -> open again
    assert b.state == "open"
    now[0] = 90.0
    b.before_call()
    b.record_success()
    assert b.state == "closed"


def test_envelope_reply_keeps_conversation() -> None:
    t = a2a.task(
        workflow_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        sender="agent:supervisor",
        recipient="agent:crm",
        intent="update_crm",
        trace_context={"trace_id": "abc"},
    )
    r = t.reply("result", {"ok": True})
    assert (r.sender, r.recipient, r.kind) == ("agent:crm", "agent:supervisor", "result")
    assert r.correlation_id == t.correlation_id
    assert r.trace_id == "abc"
    assert r.id != t.id
