"""Worker settings (env-driven)."""

import socket

from pydantic import Field, model_validator
from pydantic_settings import SettingsConfigDict

from aboa_common.settings import BaseServiceSettings


class WorkerSettings(BaseServiceSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "aboa-worker"
    consumer_name: str = Field(default_factory=socket.gethostname)
    # Checkpoints (libpq or SQLAlchemy URL, app role). Empty = in-memory (dev only).
    checkpoint_database_url: str = ""
    # Tool domain -> MCP streamable-HTTP endpoint.
    mcp_servers: dict[str, str] = Field(
        default_factory=lambda: {
            "email": "http://localhost:8101/mcp",
            "crm": "http://localhost:8102/mcp",
            "kb": "http://localhost:8103/mcp",
        }
    )
    mcp_timeout_seconds: float = 30.0
    agent_signing_key_file: str = "/run/aboa/keys/agent-signing.pem"
    agent_token_ttl_seconds: int = 300
    concurrency: int = 4
    lock_ttl_ms: int = 60_000
    reclaim_idle_ms: int = 120_000
    max_failures: int = 5

    @model_validator(mode="after")
    def _durable_outside_dev(self) -> "WorkerSettings":
        if self.environment != "dev" and not self.checkpoint_database_url:
            raise ValueError("CHECKPOINT_DATABASE_URL is required outside ENVIRONMENT=dev")
        return self
