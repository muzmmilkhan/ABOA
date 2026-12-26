from fastapi.testclient import TestClient

from aboa_api.main import create_app

client = TestClient(create_app())


def test_live() -> None:
    resp = client.get("/api/v1/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_ready_reports_service_metadata() -> None:
    body = client.get("/api/v1/health/ready").json()
    assert body["status"] == "ok"
    assert body["service"] == "aboa-api"
    assert body["environment"] == "dev"
