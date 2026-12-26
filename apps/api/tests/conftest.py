from collections.abc import AsyncIterator
from dataclasses import dataclass

import fakeredis
import httpx
import pytest
from fastapi import FastAPI

from aboa_api.config import ApiSettings
from aboa_api.main import create_app

DEV_SECRET = "test-dev-secret-that-is-at-least-32-chars"
UNREACHABLE_DB = "postgresql+asyncpg://nobody@/nodb?host=/nonexistent-socket-dir"


def make_settings(database_url: str = UNREACHABLE_DB, **overrides: object) -> ApiSettings:
    return ApiSettings(
        database_url=database_url,
        environment="dev",
        auth_mode="dev",
        dev_jwt_secret=DEV_SECRET,
        **overrides,  # type: ignore[arg-type]
    )


@dataclass
class ApiHarness:
    app: FastAPI
    client: httpx.AsyncClient
    redis_server: fakeredis.FakeServer

    def token(self, email: str) -> str:
        return str(self.app.state.verifier.issue_dev_token(email)[0])

    def auth(self, email: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(email)}"}

    @property
    def redis(self) -> fakeredis.FakeAsyncRedis:
        return self.app.state.redis  # type: ignore[no-any-return]


async def build_harness(database_url: str) -> AsyncIterator[ApiHarness]:
    server = fakeredis.FakeServer()
    app = create_app(
        make_settings(database_url),
        redis_factory=lambda _s: fakeredis.FakeAsyncRedis(server=server),
        configure_telemetry=False,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield ApiHarness(app=app, client=client, redis_server=server)


@pytest.fixture
async def api_no_db() -> AsyncIterator[ApiHarness]:
    """App whose database is unreachable: for auth, error-format, and health tests."""
    async for h in build_harness(UNREACHABLE_DB):
        yield h
