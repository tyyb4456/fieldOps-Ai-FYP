"""Application settings.

All configuration comes from environment variables (or a local ``.env`` file in
development). See ``backend/.env.example`` for the full list. Secrets are never
committed; ``.env`` is gitignored.
"""

from enum import StrEnum
from functools import lru_cache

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


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "FieldOps AI"
    log_level: str = "INFO"

    # Comma-separated list in the environment, e.g. "http://localhost:5173".
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://fieldops:fieldops@localhost:5432/fieldops"
    )
    redis_url: str = "redis://localhost:6379/0"

    # Clerk (wired in Phase 2).
    clerk_issuer: str | None = None
    clerk_jwks_url: str | None = None
    clerk_secret_key: SecretStr | None = None

    llm_trace_mode: LlmTraceMode = LlmTraceMode.OFF

    @model_validator(mode="after")
    def _production_guards(self) -> "Settings":
        if self.app_env is AppEnv.PRODUCTION and self.llm_trace_mode is LlmTraceMode.FULL:
            raise ValueError("LLM_TRACE_MODE=full is not allowed in production (Doc 11 §16.6)")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnv.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
