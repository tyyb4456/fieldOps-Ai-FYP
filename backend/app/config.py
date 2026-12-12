"""Application settings.

All configuration comes from environment variables (or a local ``.env`` file in
development). See ``backend/.env.example`` for the full list. Secrets are never
committed; ``.env`` is gitignored.
"""

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class LlmTraceMode(StrEnum):
    """Doc 11 §16.6. Production refuses ``full``."""

    OFF = "off"
    METADATA_ONLY = "metadata_only"
    MASKED = "masked"
    FULL = "full"


_LOCAL_DATABASE_URL = "postgresql+psycopg://fieldops:fieldops@localhost:5432/fieldops"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "FieldOps AI"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Comma-separated list in the environment, e.g. "http://localhost:5173".
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    database_url: SecretStr = SecretStr(_LOCAL_DATABASE_URL)
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    # Transactions are short (Doc 02 §2.17), so a slow statement is a fault, not normal work.
    db_statement_timeout_ms: int = Field(default=15_000, ge=100)
    db_connect_timeout_s: int = Field(default=5, ge=1)

    redis_url: str = "redis://localhost:6379/0"

    # Clerk (wired in Phase 2).
    clerk_issuer: str | None = None
    clerk_jwks_url: str | None = None
    clerk_secret_key: SecretStr | None = None

    llm_trace_mode: LlmTraceMode = LlmTraceMode.OFF

    @model_validator(mode="after")
    def _deployment_guards(self) -> "Settings":
        if self.app_env is AppEnv.PRODUCTION and self.llm_trace_mode is LlmTraceMode.FULL:
            raise ValueError("LLM_TRACE_MODE=full is not allowed in production (Doc 11 §16.6)")
        if self.is_deployed:
            if self.database_url.get_secret_value() == _LOCAL_DATABASE_URL:
                raise ValueError("DATABASE_URL must be set outside local development")
            if "*" in self.cors_allowed_origins:
                raise ValueError("CORS_ALLOWED_ORIGINS must list exact origins (Doc 11 §8.2)")
        return self

    @property
    def is_deployed(self) -> bool:
        """Staging or production: real users or shared data."""
        return self.app_env in (AppEnv.STAGING, AppEnv.PRODUCTION)

    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnv.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
