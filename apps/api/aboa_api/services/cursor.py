"""Opaque keyset cursors: base64url("<iso timestamp>|<uuid>")."""

import base64
from datetime import datetime
from uuid import UUID

from aboa_api.errors import ProblemError


def encode(ts: datetime, id_: UUID) -> str:
    return base64.urlsafe_b64encode(f"{ts.isoformat()}|{id_}".encode()).decode().rstrip("=")


def decode(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        ts, id_ = raw.split("|", 1)
        return datetime.fromisoformat(ts), UUID(id_)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProblemError(400, "Bad Request", "Invalid cursor") from exc
