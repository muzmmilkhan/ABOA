"""Redaction for persisted tool arguments/results and audit details.

Values under sensitive keys are replaced; e-mail addresses anywhere are masked to their domain.
Full values live only where the workflow needs them (checkpoint state, approval proposals,
``tool_invocations.result`` for replay).
"""

import re
from typing import Any

SENSITIVE_KEYS = frozenset(
    {
        "body",
        "body_text",
        "body_html",
        "password",
        "secret",
        "token",
        "api_key",
        "authorization",
        "phone",
        "agent_token",
    }
)
_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
MAX_STRING = 500


def redact(value: Any, *, key: str | None = None) -> Any:
    if key is not None and key.lower() in SENSITIVE_KEYS:
        return "[redacted]"
    if isinstance(value, dict):
        return {k: redact(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        masked = _EMAIL.sub(r"\1***@\2", value)
        return masked if len(masked) <= MAX_STRING else masked[:MAX_STRING] + "…"
    return value
