"""Base settings shared by every ABOA service (12-factor, env-driven)."""

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["dev", "staging", "prod"]


class BaseServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "aboa"
    environment: Environment = "dev"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://aboa:aboa@localhost:5432/aboa"
    redis_url: str = "redis://localhost:6379/0"
