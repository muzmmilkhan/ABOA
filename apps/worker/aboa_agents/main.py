"""Worker entrypoint: ``python -m aboa_agents.main``."""

import asyncio
import logging
import signal

from redis.asyncio import Redis

from aboa_agents.config import WorkerSettings
from aboa_agents.events import RedisEventSink
from aboa_agents.runtime.checkpointer import open_checkpointer
from aboa_agents.runtime.gateway import ToolGateway
from aboa_agents.runtime.pg_store import PostgresRuntimeStore
from aboa_agents.runtime.runner import WorkflowRunner
from aboa_agents.runtime.transport import McpToolTransport
from aboa_agents.runtime.worker import Worker
from aboa_common.agent_identity import AgentTokenIssuer, load_key_file
from aboa_common.db.session import create_engine, create_sessionmaker
from aboa_common.telemetry import setup_logging, setup_tracing

log = logging.getLogger(__name__)


async def run(settings: WorkerSettings) -> None:  # pragma: no cover - exercised by compose
    engine = create_engine(settings.database_url)
    redis = Redis.from_url(settings.redis_url)
    issuer = AgentTokenIssuer(
        load_key_file(settings.agent_signing_key_file), ttl_seconds=settings.agent_token_ttl_seconds
    )
    store = PostgresRuntimeStore(create_sessionmaker(engine))
    transport = McpToolTransport(settings.mcp_servers, timeout_seconds=settings.mcp_timeout_seconds)
    async with open_checkpointer(settings.checkpoint_database_url) as checkpointer:
        runner = WorkflowRunner(
            store=store,
            gateway=ToolGateway(store, transport, issuer),
            checkpointer=checkpointer,
            events=RedisEventSink(redis),
        )
        worker = Worker(
            redis,
            runner,
            consumer=settings.consumer_name,
            concurrency=settings.concurrency,
            lock_ttl_ms=settings.lock_ttl_ms,
            reclaim_idle_ms=settings.reclaim_idle_ms,
            max_failures=settings.max_failures,
        )
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, worker.stop)
        try:
            await worker.run_forever()
        finally:
            await redis.aclose()
            await engine.dispose()


def main() -> None:  # pragma: no cover
    settings = WorkerSettings()
    setup_logging(settings.log_level)
    setup_tracing(settings.service_name, settings.environment)
    asyncio.run(run(settings))


if __name__ == "__main__":  # pragma: no cover
    main()
