"""Liveness / readiness probes (LLD section 3.1). Readiness checks PostgreSQL and Redis."""

import asyncio
from collections.abc import Awaitable
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aboa_api import __version__
from aboa_api.config import ApiSettings
from aboa_api.deps import get_redis, get_sessionmaker, get_settings

router = APIRouter(prefix="/health", tags=["health"])
CHECK_TIMEOUT_S = 2.0


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


async def _check_db(factory: async_sessionmaker[AsyncSession]) -> str:
    async with factory() as session:
        await session.execute(text("SELECT 1"))
    return "ok"


async def _check_redis(redis: Redis) -> str:
    await redis.ping()
    return "ok"


async def _run(name: str, check: Awaitable[str]) -> tuple[str, str]:
    try:
        await asyncio.wait_for(check, CHECK_TIMEOUT_S)
        return name, "ok"
    except Exception as exc:
        return name, f"error: {type(exc).__name__}"


@router.get("/ready")
async def ready(
    response: Response,
    settings: Annotated[ApiSettings, Depends(get_settings)],
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessionmaker)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> dict[str, object]:
    checks = dict(
        await asyncio.gather(
            _run("database", _check_db(factory)), _run("redis", _check_redis(redis))
        )
    )
    ok = all(v == "ok" for v in checks.values())
    if not ok:
        response.status_code = 503
    return {
        "status": "ok" if ok else "unavailable",
        "service": settings.service_name,
        "version": __version__,
        "environment": settings.environment,
        "checks": checks,
    }
