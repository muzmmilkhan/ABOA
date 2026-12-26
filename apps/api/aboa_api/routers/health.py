"""Liveness / readiness probes (LLD section 3.1).

Readiness dependency checks (PostgreSQL, Redis) are added in Phase 1.
"""

from fastapi import APIRouter

from aboa_api import __version__
from aboa_api.config import get_settings

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready() -> dict[str, object]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.service_name,
        "version": __version__,
        "environment": settings.environment,
        "checks": {},
    }
