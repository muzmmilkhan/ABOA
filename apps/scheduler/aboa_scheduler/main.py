"""Scheduler entrypoint: ``python -m aboa_scheduler.main``."""

import asyncio
import signal

from redis.asyncio import Redis

from aboa_common.db.session import create_engine, create_sessionmaker
from aboa_common.settings import BaseServiceSettings
from aboa_common.telemetry import setup_logging
from aboa_scheduler.pg_repository import PostgresTimerRepository
from aboa_scheduler.service import Scheduler


class SchedulerSettings(BaseServiceSettings):
    service_name: str = "aboa-scheduler"
    tick_interval_seconds: float = 1.0
    stall_after_seconds: int = 600


async def run(settings: SchedulerSettings) -> None:  # pragma: no cover - exercised by compose
    engine = create_engine(settings.database_url)
    redis = Redis.from_url(settings.redis_url)
    scheduler = Scheduler(
        redis,
        PostgresTimerRepository(create_sessionmaker(engine)),
        stall_after_s=settings.stall_after_seconds,
    )
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, scheduler.stop)
    try:
        await scheduler.run_forever(settings.tick_interval_seconds)
    finally:
        await redis.aclose()
        await engine.dispose()


def main() -> None:  # pragma: no cover
    settings = SchedulerSettings()
    setup_logging(settings.log_level)
    asyncio.run(run(settings))


if __name__ == "__main__":  # pragma: no cover
    main()
