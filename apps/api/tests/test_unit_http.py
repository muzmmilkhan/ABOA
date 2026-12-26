import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aboa_api.errors import PROBLEM_JSON
from aboa_api.main import create_app
from aboa_api.services import cursor

from .conftest import ApiHarness, make_settings


async def test_live(api_no_db: ApiHarness) -> None:
    resp = await api_no_db.client.get("/api/v1/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_ready_reports_failed_dependency(api_no_db: ApiHarness) -> None:
    resp = await api_no_db.client.get("/api/v1/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["redis"] == "ok"
    assert body["checks"]["database"].startswith("error")


async def test_missing_token_is_problem_details(api_no_db: ApiHarness) -> None:
    resp = await api_no_db.client.get("/api/v1/workflows")
    assert resp.status_code == 401
    assert resp.headers["content-type"] == PROBLEM_JSON
    assert resp.headers["www-authenticate"] == "Bearer"
    body = resp.json()
    assert body["title"] == "Unauthorized"
    assert body["instance"] == "/api/v1/workflows"


async def test_invalid_token_rejected(api_no_db: ApiHarness) -> None:
    resp = await api_no_db.client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid or expired token"


async def test_unknown_route_and_validation_are_problem_details(api_no_db: ApiHarness) -> None:
    resp = await api_no_db.client.get("/api/v1/nope")
    assert resp.status_code == 404
    assert resp.headers["content-type"] == PROBLEM_JSON
    resp = await api_no_db.client.post("/api/v1/auth/dev-login", json={"email": "not-an-email"})
    assert resp.status_code == 422
    assert resp.json()["errors"][0]["loc"] == ["body", "email"]


async def test_auth_config_dev(api_no_db: ApiHarness) -> None:
    resp = await api_no_db.client.get("/api/v1/auth/config")
    assert resp.json() == {"mode": "dev", "issuer": None, "client_id": None, "scopes": None}


def test_cursor_roundtrip_and_garbage() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from aboa_api.errors import ProblemError

    ts, id_ = datetime.now(UTC), uuid4()
    assert cursor.decode(cursor.encode(ts, id_)) == (ts, id_)
    with pytest.raises(ProblemError):
        cursor.decode("!!!garbage")


def test_websocket_rejects_bad_auth() -> None:
    app = create_app(make_settings(ws_auth_timeout_seconds=0.2), configure_telemetry=False)
    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/ws") as ws:
            ws.send_json({"type": "auth", "token": "garbage"})
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 4401
        with client.websocket_connect("/api/v1/ws") as ws:  # no auth message -> timeout
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 4401


@pytest.mark.parametrize("action", ["pause", "resume", "cancel", "retry-step"])
async def test_custom_method_routes_resolve(api_no_db: ApiHarness, action: str) -> None:
    from uuid import uuid4

    resp = await api_no_db.client.post(f"/api/v1/workflows/{uuid4()}:{action}")
    assert resp.status_code == 401  # matched the route and reached auth (not 404/405)
    bad = await api_no_db.client.post(f"/api/v1/workflows/not-a-uuid:{action}")
    assert bad.status_code in (401, 422)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("rep@aboa.local", "rep@aboa.local"),  # seeded dev users use the special-use .local TLD
        ("  Admin@ABOA.Local ", "admin@aboa.local"),
        ("x@1a2b3c4d.test", "x@1a2b3c4d.test"),  # DB test fixtures use .test
    ],
)
def test_dev_login_accepts_special_use_domains(raw: str, expected: str) -> None:
    from aboa_api.schemas.auth import DevLoginRequest

    assert DevLoginRequest(email=raw).email == expected


@pytest.mark.parametrize("bad", ["not-an-email", "a@b", "a b@c.d", "a@@b.c", ""])
def test_dev_login_rejects_malformed_email(bad: str) -> None:
    from pydantic import ValidationError

    from aboa_api.schemas.auth import DevLoginRequest

    with pytest.raises(ValidationError):
        DevLoginRequest(email=bad)
