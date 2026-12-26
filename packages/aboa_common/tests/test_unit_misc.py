import json
import logging

from opentelemetry import trace

from aboa_common.audit import compute_hash
from aboa_common.telemetry import JsonFormatter, setup_tracing
from aboa_common.workflow_states import OPERATOR_TRANSITIONS, TERMINAL, WorkflowStatus


def test_hash_is_deterministic_and_chained() -> None:
    entry = {"action": "x", "details": {"b": 1, "a": 2}}
    reordered = {"details": {"a": 2, "b": 1}, "action": "x"}
    assert compute_hash(entry, None) == compute_hash(reordered, None)
    assert compute_hash(entry, None) != compute_hash(entry, "prev")
    assert compute_hash(entry, "p") != compute_hash({**entry, "action": "y"}, "p")


def test_terminal_states_cannot_be_operated_on() -> None:
    for action, (sources, _target) in OPERATOR_TRANSITIONS.items():
        assert not sources & TERMINAL, action
    assert WorkflowStatus.PAUSED not in OPERATOR_TRANSITIONS["pause"][0]


def test_json_logs_include_trace_ids_and_extras() -> None:
    setup_tracing("test-svc", "dev")
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "hello %s", ("world",), None)
    record.workflow_id = "wf-1"
    with trace.get_tracer("t").start_as_current_span("span"):
        out = json.loads(JsonFormatter().format(record))
    assert out["msg"] == "hello world"
    assert out["workflow_id"] == "wf-1"
    assert len(out["trace_id"]) == 32
