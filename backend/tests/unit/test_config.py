import pytest
from pydantic import SecretStr, ValidationError

from app.config import AppEnv, LlmTraceMode, Settings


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
            cors_allowed_origins=["*"],
            _env_file=None,
        )
