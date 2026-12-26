"""LangGraph checkpointer (working memory for durable execution, HLD section 5).

Checkpoints live in their own Postgres schema, ``langgraph``, so the runtime role can be granted
full DML there without touching the business tables in ``public`` (for example the append-only
``audit_log``). Checkpoints are keyed by thread id (``wf-<workflow uuid>``) and are only read by
the worker, which looks up a workflow under RLS before touching its thread.

Setup runs once per deploy with owner credentials (compose: the ``migrate`` service):

    python -m aboa_agents.runtime.checkpointer setup   # uses CHECKPOINT_SETUP_DATABASE_URL
"""

import argparse
import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

SCHEMA = "langgraph"
APP_ROLE = "aboa_app"


def with_search_path(url: str, schema: str = SCHEMA) -> str:
    """Append ``options=-c search_path=<schema>`` to a libpq URL."""
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}options={quote(f'-csearch_path={schema}')}"


def to_libpq(url: str) -> str:
    """Accept SQLAlchemy-style URLs (``postgresql+asyncpg://``) as well as plain libpq ones."""
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


@asynccontextmanager
async def open_checkpointer(url: str | None) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    """Postgres saver for ``url``; in-memory saver when ``url`` is empty (dev only)."""
    if not url:
        yield InMemorySaver()
        return
    async with AsyncPostgresSaver.from_conn_string(with_search_path(to_libpq(url))) as saver:
        yield saver


async def setup(owner_url: str) -> None:
    import psycopg

    base = to_libpq(owner_url)
    async with await psycopg.AsyncConnection.connect(base, autocommit=True) as conn:
        await conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    async with AsyncPostgresSaver.from_conn_string(with_search_path(base)) as saver:
        await saver.setup()
    async with await psycopg.AsyncConnection.connect(base, autocommit=True) as conn:
        await conn.execute(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {APP_ROLE}")
        await conn.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {SCHEMA} TO {APP_ROLE}"
        )
        await conn.execute(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA {SCHEMA} "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
        )


def main(argv: list[str] | None = None) -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(prog="python -m aboa_agents.runtime.checkpointer")
    parser.add_argument("command", choices=["setup"])
    parser.parse_args(argv)
    url = (
        os.environ.get("CHECKPOINT_SETUP_DATABASE_URL") or os.environ["ABOA_MIGRATION_DATABASE_URL"]
    )
    asyncio.run(setup(url))
    print("checkpointer schema ready")


if __name__ == "__main__":  # pragma: no cover
    main()
