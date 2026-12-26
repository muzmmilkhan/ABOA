from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from redis.asyncio import Redis

from aboa_api import __version__, errors
from aboa_api.auth.tokens import TokenVerifier
from aboa_api.config import ApiSettings, get_settings
from aboa_api.realtime import hub
from aboa_api.routers import audit, auth, health, workflows
from aboa_common.db.session import create_engine, create_sessionmaker
from aboa_common.telemetry import setup_logging, setup_tracing

RedisFactory = Callable[[ApiSettings], Redis]


def _default_redis(settings: ApiSettings) -> Redis:
    return Redis.from_url(settings.redis_url)


def create_app(
    settings: ApiSettings | None = None,
    *,
    redis_factory: RedisFactory = _default_redis,
    verifier: TokenVerifier | None = None,
    configure_telemetry: bool = True,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        if configure_telemetry:
            SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine)
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.redis = redis_factory(settings)
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await engine.dispose()

    app = FastAPI(title="ABOA API", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.verifier = verifier or TokenVerifier(settings)
    errors.install(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type"],
    )
    for r in (health.router, auth.router, workflows.router, audit.router, hub.router):
        app.include_router(r, prefix=settings.api_prefix)

    if configure_telemetry:
        setup_logging(settings.log_level)
        setup_tracing(settings.service_name, settings.environment)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health/live,health/ready")
        RedisInstrumentor().instrument()
    return app


def app() -> FastAPI:
    """ASGI factory: ``uvicorn --factory aboa_api.main:app``."""
    return create_app()
