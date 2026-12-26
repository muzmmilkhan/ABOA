from fastapi import FastAPI

from aboa_api import __version__
from aboa_api.config import get_settings
from aboa_api.routers import health


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="ABOA API", version=__version__)
    app.include_router(health.router, prefix=settings.api_prefix)
    return app


app = create_app()
