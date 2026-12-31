"""Application settings.

All configuration comes from environment variables (or a local ``.env`` file in
development). See ``backend/.env.example`` for the full list. Secrets are never
committed; ``.env`` is gitignored.
"""

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from pydantic import BeforeValidator, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.domain.backups import MOST_HOURS_BETWEEN
from app.domain.conversations.runs import MESSAGES_PER_HOUR
from app.domain.evidence.rules import FILES_PER_HOUR, UNUSED_FILE_HOURS
from app.domain.knowledge.documents import UPLOADS_PER_HOUR
from app.domain.organizations.rules import INVITATIONS_PER_HOUR
from app.domain.retention.rules import CONTENT_MONTHS
from app.domain.setup.imports import IMPORTS_PER_HOUR


def _nothing(value: object) -> object:
    """A file of a secret that is not used is empty."""
    return None if value == "" else value


Key = Annotated[SecretStr | None, BeforeValidator(_nothing)]


def _password_is_weak(address: SecretStr) -> bool:
    password = urlsplit(address.get_secret_value()).password or ""
    return len(unquote(password)) < SHORTEST_PASSWORD


def _names(value: object) -> object:
    if isinstance(value, str):
        return {name.strip().lower() for name in value.split(",") if name.strip()}
    return value


# "admin, investigation": simple to write in a hurry, so it is no JSON.
Names = Annotated[frozenset[str], NoDecode, BeforeValidator(_names)]


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class Program(StrEnum):
    """The programs of a server, each in a container of its own (ADR 0016). ``start`` of
    ``app.commands`` knows how to start them."""

    API = "api"
    # The queues for housekeeping, emails and invitations.
    GENERAL = "general"
    WORKFLOW = "workflow"
    # Opens the files of strangers, so it gets no key of anybody.
    INGESTION = "ingestion"
    DISPATCHER = "dispatcher"
    BEAT = "beat"
    BACKUP = "backup"
    # What a person starts by hand.
    COMMANDS = "commands"
    # The same for migrations and for bringing everything back, with the owner of the database.
    OWNER = "owner"


# Who gets which key on a server. The others start without it, and nobody can take it from them.
NEEDS_CLERK = frozenset({Program.API, Program.GENERAL, Program.COMMANDS})
NEEDS_RESEND = frozenset({Program.GENERAL})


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
    # A real model (ADR 0010). Without a key the app starts, and the chat is hidden.
    AGENT = "agent"


class InvestigationModel(StrEnum):
    """Who investigates a complaint before the assignment (ADR 0011 decision 7)."""

    # A plain report of the facts. No model is asked.
    OFF = "off"
    # The investigation agent, with the model of LLM_PROVIDER and LLM_MODEL.
    AGENT = "agent"


class MalwareScanner(StrEnum):
    """Who looks for viruses in new documents and in the PDFs of complaints and jobs
    (ADR 0014, 0015)."""

    # No document passes the checks.
    OFF = "off"
    # Windows Defender, for development on Windows.
    DEFENDER = "defender"
    # ClamAV, in a container of its own (ADR 0016).
    CLAMAV = "clamav"
    # Knows only a virus made for tests. Staging and production refuse it.
    FAKE = "fake"


class EmbedderChoice(StrEnum):
    """Who turns the text of documents into vectors (ADR 0014). No text leaves the server."""

    # Documents are read, but cannot be published.
    OFF = "off"
    # A model on this computer. ``python -m app.commands fetch-embedding-model`` gets it.
    LOCAL = "local"
    # Knows only which words are the same. Staging and production refuse it.
    FAKE = "fake"


class EmailSenderChoice(StrEnum):
    """Who sends the emails of notifications (ADR 0015). Invitations are sent by Clerk."""

    # Nobody. The app itself works the same.
    OFF = "off"
    RESEND = "resend"


class LlmProvider(StrEnum):
    # Free models, for made-up data only: development and staging. Production refuses it.
    XKIRO = "xkiro"
    OPENAI = "openai"


_FREE = ":free"
_XKIRO_MODEL = "qwen/qwen3.7-max:free"
_XKIRO_RESERVE = "meta/muse-ember-1.1:free"

_LOCAL_DATABASE_URL = "postgresql+psycopg://fieldops:fieldops@localhost:5432/fieldops"
_LOCAL_FRONTEND = "http://localhost:5173"
BACKEND = Path(__file__).resolve().parents[1]
# On a server the secrets are files here, one for each, with the name of its setting in small
# letters. Everybody who may look at a container can read its environment, but not these.
SECRETS = Path("/run/secrets")
# Of a password that nobody has to remember.
SHORTEST_PASSWORD = 16
_LOCAL_STORAGE = BACKEND / "storage"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # An empty line in .env, such as "CLERK_ISSUER=", means "not set".
        env_ignore_empty=True,
        # Otherwise the error about one wrong setting would also show the secrets.
        hide_input_in_errors=True,
        secrets_dir=SECRETS if SECRETS.is_dir() else None,
    )

    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "FieldOps AI"
    # Set by ``start``. None: a computer for development, where one file has all secrets.
    program: Program | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Comma-separated list in the environment, e.g. "http://localhost:5173".
    cors_allowed_origins: list[str] = Field(default_factory=lambda: [_LOCAL_FRONTEND])

    database_url: SecretStr = SecretStr(_LOCAL_DATABASE_URL)
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    # Transactions are short (Doc 02 §2.17), so a slow statement is a fault, not normal work.
    db_statement_timeout_ms: int = Field(default=15_000, ge=100)
    db_connect_timeout_s: int = Field(default=5, ge=1)
    # Of one process of the API. The others wait in line, for 5 seconds at most. More at once only
    # makes all of them slower (ADR 0016). The rest of the connections are for the health check and
    # the chat.
    requests_at_once: int = Field(default=10, ge=1)

    # The address of a server has a password in it.
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")

    # The lifecycle workflow (Doc 06 §8, §13; ADR 0002). Connections for the checkpointer, in
    # each worker process.
    checkpoint_pool_size: int = Field(default=4, ge=1, le=50)
    # Who advances a run holds its lease this long, and renews it three times in that time.
    workflow_lease_seconds: int = Field(default=30, ge=3, le=600)
    # Steps of the graph in one task. More than that is a fault, not a long workflow.
    workflow_step_limit: int = Field(default=50, ge=5, le=500)
    # A run that is pending or running, without a lease, and unchanged this long has stalled:
    # the reconciler sends it on (Doc 08 §15). Longer than the retries of one task.
    workflow_stall_seconds: int = Field(default=300, ge=10, le=86_400)
    # So often the reconciler tries; then the sweep marks the run as failed.
    workflow_recover_limit: int = Field(default=3, ge=1, le=20)
    # Checkpoints of completed and cancelled runs are deleted this long after the end.
    checkpoint_retention_days: int = Field(default=30, ge=1, le=3650)

    # Clerk (ADR 0005). Without these the app starts, but nobody can sign in.
    clerk_issuer: str | None = None
    clerk_jwks_url: str | None = None
    clerk_secret_key: Key = None
    # Origins whose session tokens we accept (the "azp" claim).
    clerk_authorized_parties: list[str] = Field(default_factory=lambda: [_LOCAL_FRONTEND])

    # Where the web app runs. Invitation links lead there.
    frontend_url: str = _LOCAL_FRONTEND
    invitation_expiry_days: int = Field(default=14, ge=1, le=365)
    # For each organization, new ones and resent ones together (ADR 0008).
    invitations_per_hour: int = Field(default=INVITATIONS_PER_HOUR, ge=1)

    # Emails about notifications (Doc 08 §14.4).
    email_sender: EmailSenderChoice = EmailSenderChoice.OFF
    # "FieldOps AI <hello@mail.example.com>". The domain must be verified at the provider.
    email_from: str | None = None
    # When it is set, nobody else gets an email. In development, an empty list means nobody.
    email_only_to: list[str] = Field(default_factory=list)
    resend_api_key: Key = None

    # Uploaded files. The API and the workers need the same folder.
    storage_folder: Path = _LOCAL_STORAGE

    # Where the proxy can be reached from inside, for example "proxy:8443". The state looks there
    # how long the certificate is still good. Not set: it does not look.
    proxy_address: str | None = None

    # Backups (ADR 0016). Only the program that makes them needs the first two.
    backup_folder: Path | None = None
    # ``python -m app.commands backup new-key`` makes it.
    backup_key_file: Path | None = None
    backup_every_hours: int = Field(default=MOST_HOURS_BETWEEN, ge=1, le=MOST_HOURS_BETWEEN)
    backup_keep_days: int = Field(default=30, ge=1, le=365)
    # The name of the container that PostgreSQL runs in. Then pg_dump and pg_restore run in a second
    # container of the same image. Not set: the ones of this computer.
    pg_tools_container: str | None = None

    # How long the words and the files of a complaint are kept after its end, and chats after their
    # last message (ADR 0016). Not less than a year: a typing mistake must not delete everything.
    content_retention_months: int = Field(default=CONTENT_MONTHS, ge=12, le=120)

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

    # Documents of the knowledge base, for each organization (ADR 0014).
    documents_per_hour: int = Field(default=UPLOADS_PER_HOUR, ge=1)
    malware_scanner: MalwareScanner = MalwareScanner.OFF
    # Only for MALWARE_SCANNER=clamav. It knows no password, so only this server may reach it.
    clamav_host: str = "localhost"
    clamav_port: int = Field(default=3310, ge=1, le=65_535)
    # With older signatures no file passes.
    clamav_max_signature_days: int = Field(default=7, ge=1, le=365)
    embedder: EmbedderChoice = EmbedderChoice.OFF
    embedding_models_folder: Path = BACKEND / "knowledge-local" / "models"

    # For each person, counted in Redis (ADR 0016). Without Redis they do not count.
    requests_per_minute: int = Field(default=300, ge=1)
    # In the knowledge base, on its page and by the assistant together.
    searches_per_minute: int = Field(default=20, ge=1)
    complaints_per_hour: int = Field(default=10, ge=1)
    notes_per_hour: int = Field(default=20, ge=1)
    # Of a customer, and reopenings with them.
    cancellations_per_hour: int = Field(default=10, ge=1)

    chat_responder: ChatResponder = ChatResponder.OFF
    # For each person in an organization (ADR 0009).
    messages_per_hour: int = Field(default=MESSAGES_PER_HOUR, ge=1)

    investigation_model: InvestigationModel = InvestigationModel.OFF

    # Single agents and tools that are off (ADR 0016). ``app.ai.switches`` knows the names, and the
    # API and the workers do not start with a wrong one.
    agents_off: Names = frozenset()
    tools_off: Names = frozenset()

    # Only for CHAT_RESPONDER=agent and INVESTIGATION_MODEL=agent.
    llm_provider: LlmProvider = LlmProvider.XKIRO
    # Not set: the free models, or an error for a provider that costs money.
    llm_model: str | None = None
    # Takes over when the first one cannot be reached.
    llm_reserve_model: str | None = None
    xkiro_api_key: Key = None
    openai_api_key: Key = None
    # Read and written tokens for one day in UTC, for this server and for each person.
    llm_tokens_per_day: int = Field(default=400_000, ge=1)
    llm_tokens_per_person_per_day: int = Field(default=150_000, ge=1)

    llm_trace_mode: LlmTraceMode = LlmTraceMode.OFF

    @model_validator(mode="after")
    def _deployment_guards(self) -> "Settings":
        if self.llm_trace_mode is not LlmTraceMode.OFF:
            # Later only production refuses ``full``.
            raise ValueError("LLM_TRACE_MODE must be off until traces are masked (ADR 0010)")
        if self.app_env is AppEnv.PRODUCTION and self.chat_responder is ChatResponder.STAND_IN:
            raise ValueError("CHAT_RESPONDER=stand_in is not allowed in production (ADR 0009)")
        if self.is_deployed:
            if self.log_level != "INFO":
                # DEBUG of a library can hold whole messages, and with less than INFO nobody sees
                # who opened a file or was refused (ADR 0016).
                raise ValueError("LOG_LEVEL must be INFO in staging and production")
            if self.malware_scanner is MalwareScanner.FAKE:
                raise ValueError("MALWARE_SCANNER=fake is only for development (ADR 0014)")
            if self.embedder is EmbedderChoice.FAKE:
                raise ValueError("EMBEDDER=fake is only for development (ADR 0014)")
            if self.database_url.get_secret_value() == _LOCAL_DATABASE_URL:
                raise ValueError("DATABASE_URL must be set outside local development")
            for name, address in (
                ("DATABASE_URL", self.database_url),
                ("REDIS_URL", self.redis_url),
            ):
                if _password_is_weak(address):
                    raise ValueError(
                        f"{name} needs a password of at least {SHORTEST_PASSWORD} characters"
                    )
            if self.storage_folder == _LOCAL_STORAGE or not self.storage_folder.is_absolute():
                raise ValueError("STORAGE_FOLDER must be an absolute path outside the code")
            if "*" in self.cors_allowed_origins:
                raise ValueError("CORS_ALLOWED_ORIGINS must list exact origins (Doc 11 §8.2)")
            if not (self.clerk_issuer and self.clerk_jwks_url):
                raise ValueError("CLERK_ISSUER and CLERK_JWKS_URL must be set")
            if self.clerk_secret_key is None:
                if self.program is None or self.program in NEEDS_CLERK:
                    raise ValueError("CLERK_SECRET_KEY must be set")
            elif self.is_production and self.clerk_secret_key.get_secret_value().startswith(
                "sk_test_"
            ):
                raise ValueError("CLERK_SECRET_KEY is one for development (sk_test_)")
            for url in (self.frontend_url, *self.clerk_authorized_parties):
                if not url.startswith("https://"):
                    raise ValueError(
                        "FRONTEND_URL and CLERK_AUTHORIZED_PARTIES must be https origins"
                    )
        return self

    @model_validator(mode="after")
    def _emails(self) -> "Settings":
        sends = self.program is None or self.program in NEEDS_RESEND
        if self.email_sender is EmailSenderChoice.RESEND and not (
            self.email_from and (self.resend_api_key or not sends)
        ):
            raise ValueError("EMAIL_SENDER=resend needs RESEND_API_KEY and EMAIL_FROM")
        return self

    @model_validator(mode="after")
    def _models(self) -> "Settings":
        if (
            self.chat_responder is not ChatResponder.AGENT
            and self.investigation_model is InvestigationModel.OFF
        ):
            return self
        if self.llm_provider is LlmProvider.XKIRO:
            if self.is_production:
                # Staging has made-up data only (ADR 0018).
                raise ValueError("LLM_PROVIDER=xkiro is not allowed in production (ADR 0010, 0018)")
            if self.llm_model is None:
                self.llm_model = _XKIRO_MODEL
                self.llm_reserve_model = self.llm_reserve_model or _XKIRO_RESERVE
            for name in (self.llm_model, self.llm_reserve_model):
                if name is not None and not name.endswith(_FREE):
                    raise ValueError("With LLM_PROVIDER=xkiro only models with :free are allowed")
        elif self.llm_model is None:
            raise ValueError("LLM_MODEL must be set for this LLM_PROVIDER")
        return self

    @property
    def llm_main_model(self) -> str:
        if self.llm_model is None:
            raise RuntimeError("only an agent has a model")
        return self.llm_model

    @property
    def llm_api_key(self) -> SecretStr | None:
        keys = {
            LlmProvider.XKIRO: self.xkiro_api_key,
            LlmProvider.OPENAI: self.openai_api_key,
        }
        return keys[self.llm_provider]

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
    def expects_backups(self) -> bool:
        """The API and the workers do not know where they are, only that there must be some."""
        return self.is_deployed or self.backup_folder is not None

    @property
    def logs_error_texts(self) -> bool:
        """The text of an error can quote what a person has written."""
        return self.app_env is AppEnv.DEVELOPMENT

    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnv.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
