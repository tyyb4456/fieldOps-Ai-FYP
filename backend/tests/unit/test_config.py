from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.config import BACKEND, AppEnv, ChatResponder, LlmTraceMode, Settings


def test_production_refuses_full_tracing() -> None:
    with pytest.raises(ValidationError, match="not allowed in production"):
        Settings(
            app_env=AppEnv.PRODUCTION,
            llm_trace_mode=LlmTraceMode.FULL,
            _env_file=None,
        )


def test_development_allows_full_tracing() -> None:
    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        llm_trace_mode=LlmTraceMode.FULL,
        _env_file=None,
    )

    assert settings.llm_trace_mode is LlmTraceMode.FULL


def test_database_url_is_not_leaked_in_repr() -> None:
    settings = Settings(_env_file=None)

    assert "fieldops:fieldops" not in repr(settings)


@pytest.mark.parametrize("env", [AppEnv.STAGING, AppEnv.PRODUCTION])
def test_deployed_environments_refuse_local_defaults(
    env: AppEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="DATABASE_URL must be set"):
        Settings(app_env=env, _env_file=None)
    with pytest.raises(ValidationError, match="exact origins"):
        Settings(
            app_env=env,
            database_url=SecretStr("postgresql+psycopg://app@db/app"),
            storage_folder=Path(Path(__file__).anchor) / "fieldops-files",
            cors_allowed_origins=["*"],
            _env_file=None,
        )


def _deployed(**values: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": AppEnv.PRODUCTION,
        "database_url": SecretStr("postgresql+psycopg://app@db/app"),
        "clerk_issuer": "https://clerk.example.test",
        "clerk_jwks_url": "https://clerk.example.test/.well-known/jwks.json",
        "clerk_secret_key": SecretStr("made-up"),
        "clerk_authorized_parties": ["https://app.example.test"],
        "frontend_url": "https://app.example.test",
        "storage_folder": Path(__file__).anchor + "fieldops-files",
    }
    return Settings(_env_file=None, **{**defaults, **values})  # type: ignore[arg-type]


@pytest.mark.parametrize("folder", [BACKEND / "storage", "files"])
def test_deployed_environments_keep_uploads_outside_the_code(folder: object) -> None:
    with pytest.raises(ValidationError, match="STORAGE_FOLDER"):
        _deployed(storage_folder=folder)


def test_deployed_environments_need_complete_clerk_settings() -> None:
    assert _deployed().is_production
    for missing in ("clerk_issuer", "clerk_jwks_url", "clerk_secret_key"):
        with pytest.raises(ValidationError, match="must be set"):
            _deployed(**{missing: None})
    with pytest.raises(ValidationError, match="https origins"):
        _deployed(clerk_authorized_parties=["http://localhost:5173"])
    with pytest.raises(ValidationError, match="https origins"):
        _deployed(frontend_url="http://localhost:5173")


def test_clerk_keys_must_come_over_https() -> None:
    with pytest.raises(ValidationError, match="must use https"):
        Settings(clerk_jwks_url="http://clerk.example.test/jwks", _env_file=None)


def test_empty_clerk_values_count_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLERK_ISSUER", "")

    assert Settings(_env_file=None).clerk_issuer is None


def test_the_stand_in_never_answers_real_customers() -> None:
    assert Settings(_env_file=None).chat_responder is ChatResponder.OFF
    with pytest.raises(ValidationError, match="CHAT_RESPONDER"):
        _deployed(chat_responder=ChatResponder.STAND_IN)
