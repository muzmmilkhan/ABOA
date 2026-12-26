"""Programmatic migrations: ``python -m aboa_common.db.migrate [upgrade|downgrade] [target]``."""

import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["url"] = url
    return cfg


def upgrade(url: str, target: str = "head") -> None:
    command.upgrade(alembic_config(url), target)


def downgrade(url: str, target: str) -> None:
    command.downgrade(alembic_config(url), target)


def main(argv: list[str]) -> None:
    url = os.environ["ABOA_MIGRATION_DATABASE_URL"]
    action = argv[1] if len(argv) > 1 else "upgrade"
    target = argv[2] if len(argv) > 2 else ("head" if action == "upgrade" else "-1")
    (upgrade if action == "upgrade" else downgrade)(url, target)


if __name__ == "__main__":
    main(sys.argv)
