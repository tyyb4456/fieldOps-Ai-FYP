"""Application settings.

All configuration comes from environment variables (or a local ``.env`` file in
development). See ``backend/.env.example`` for the full list. Secrets are never
committed; ``.env`` is gitignored.
"""

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.conversations.runs import MESSAGES_PER_HOUR
from app.domain.evidence.rules import FILES_PER_HOUR, UNUSED_FILE_HOURS
from app.domain.organizations.rules import INVITATIONS_PER_HOUR
from app.domain.setup.imports import IMPORTS_PER_HOUR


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


class ChatResponder(StrEnum):
    """Who answers in the chat. With ``off`` the app hides the chat."""

    OFF = "off"
    # Says that it is one, and only looks things up (ADR 0009). Production refuses it.
    STAND_IN = "stand_in"


_LOCAL_DATABASE_URL = "postgresql+psycopg://fieldops:fieldops@localhost:5432/fieldops"
_LOCAL_FRONTEND = "http://localhost:5173"
BACKEND = Path(__file__).resolve().parents[1]
_LOCAL_STORAGE = BACKEND / "storage"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # An empty line in .env, such as "CLERK_ISSUER=", means "not set".
        env_ignore_empty=True,
    )

    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "FieldOps AI"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Comma-separated list in the environment, e.g. "http://localhost:5173".
    cors_allowed_origins: list[str] = Field(default_factory=lambda: [_LOCAL_FRONTEND])

    database_url: SecretStr = SecretStr(_LOCAL_DATABASE_URL)
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    # Transactions are short (Doc 02 §2.17), so a slow statement is a fault, not normal work.
    db_statement_timeout_ms: int = Field(default=15_000, ge=100)
    db_connect_timeout_s: int = Field(default=5, ge=1)

    redis_url: str = "redis://localhost:6379/0"

    # Clerk (ADR 0005). Without these the app starts, but nobody can sign in.
    clerk_issuer: str | None = None
    clerk_jwks_url: str | None = None
    clerk_secret_key: SecretStr | None = None
    # Origins whose session tokens we accept (the "azp" claim).
    clerk_authorized_parties: list[str] = Field(default_factory=lambda: [_LOCAL_FRONTEND])

    # Where the web app runs. Invitation links lead there.
    frontend_url: str = _LOCAL_FRONTEND
    invitation_expiry_days: int = Field(default=14, ge=1, le=365)
    # For each organization, new ones and resent ones together (ADR 0008).
    invitations_per_hour: int = Field(default=INVITATIONS_PER_HOUR, ge=1)

    # Uploaded files. The API and the workers need the same folder.
    storage_folder: Path = _LOCAL_STORAGE

    # CSV imports, for each organization (ADR 0008).
    imports_per_hour: int = Field(default=IMPORTS_PER_HOUR, ge=1)
    # How long a checked import waits for somebody to confirm it.
    import_expiry_days: int = Field(default=7, ge=1, le=90)
    # How long the file and its rows are kept after an import has ended (Doc 11 §17.2).
    import_retention_days: int = Field(default=30, ge=1, le=365)

    # Photos and files, for each person in an organization (ADR 0008).
    files_per_hour: int = Field(default=FILES_PER_HOUR, ge=1)
    # Drafts that no form used are deleted after this.
    unused_file_hours: int = Field(default=UNUSED_FILE_HOURS, ge=1, le=24 * 30)

    chat_responder: ChatResponder = ChatResponder.OFF
    # For each person in an organization (ADR 0009).
    messages_per_hour: int = Field(default=MESSAGES_PER_HOUR, ge=1)

    llm_trace_mode: LlmTraceMode = LlmTraceMode.OFF

    @model_validator(mode="after")
    def _deployment_guards(self) -> "Settings":
        if self.app_env is AppEnv.PRODUCTION and self.llm_trace_mode is LlmTraceMode.FULL:
            raise ValueError("LLM_TRACE_MODE=full is not allowed in production (Doc 11 §16.6)")
        if self.app_env is AppEnv.PRODUCTION and self.chat_responder is ChatResponder.STAND_IN:
            raise ValueError("CHAT_RESPONDER=stand_in is not allowed in production (ADR 0009)")
        if self.is_deployed:
            if self.database_url.get_secret_value() == _LOCAL_DATABASE_URL:
                raise ValueError("DATABASE_URL must be set outside local development")
            if self.storage_folder == _LOCAL_STORAGE or not self.storage_folder.is_absolute():
                raise ValueError("STORAGE_FOLDER must be an absolute path outside the code")
            if "*" in self.cors_allowed_origins:
                raise ValueError("CORS_ALLOWED_ORIGINS must list exact origins (Doc 11 §8.2)")
            if not (self.clerk_issuer and self.clerk_jwks_url and self.clerk_secret_key):
                raise ValueError("CLERK_ISSUER, CLERK_JWKS_URL and CLERK_SECRET_KEY must be set")
            for url in (self.frontend_url, *self.clerk_authorized_parties):
                if not url.startswith("https://"):
                    raise ValueError(
                        "FRONTEND_URL and CLERK_AUTHORIZED_PARTIES must be https origins"
                    )
        return self

    @model_validator(mode="after")
    def _clerk_urls(self) -> "Settings":
        """A wrong key URL would let someone else's keys sign our users in."""
        if self.clerk_issuer is not None:
            self.clerk_issuer = self.clerk_issuer.rstrip("/")
        for url in (self.clerk_issuer, self.clerk_jwks_url):
            if url is not None and not url.startswith("https://"):
                raise ValueError("CLERK_ISSUER and CLERK_JWKS_URL must use https")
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
