from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.config import (
    BACKEND,
    AppEnv,
    ChatResponder,
    EmailSenderChoice,
    EmbedderChoice,
    InvestigationModel,
    LlmProvider,
    LlmTraceMode,
    MalwareScanner,
    Settings,
)


@pytest.mark.parametrize("mode", set(LlmTraceMode) - {LlmTraceMode.OFF})
def test_nothing_can_be_traced_before_the_masking_exists(mode: LlmTraceMode) -> None:
    with pytest.raises(ValidationError, match="LLM_TRACE_MODE must be off"):
        Settings(llm_trace_mode=mode, _env_file=None)
    assert Settings(_env_file=None).llm_trace_mode is LlmTraceMode.OFF


def test_an_error_about_a_setting_shows_no_secret() -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(xkiro_api_key="made-up-key", db_pool_size=0, _env_file=None)
    assert "made-up-key" not in str(refused.value)


def _agent(**values: object) -> Settings:
    return Settings(_env_file=None, chat_responder=ChatResponder.AGENT, **values)  # type: ignore[arg-type]


def test_xkiro_is_free_and_never_for_production() -> None:
    assert _agent().llm_main_model.endswith(":free")
    for values in ({"llm_model": "openai/gpt-6-luna"}, {"llm_reserve_model": "qwen/qwen3.7-max"}):
        with pytest.raises(ValidationError, match=":free"):
            _agent(**values)
    with pytest.raises(ValidationError, match="not allowed in production"):
        _deployed(app_env=AppEnv.PRODUCTION, chat_responder=ChatResponder.AGENT)
    # A place to try things, with made-up data (ADR 0018).
    staging = _deployed(app_env=AppEnv.STAGING, chat_responder=ChatResponder.AGENT)
    assert staging.llm_main_model.endswith(":free")


def test_a_provider_that_costs_money_needs_a_chosen_model() -> None:
    with pytest.raises(ValidationError, match="LLM_MODEL must be set"):
        _agent(llm_provider=LlmProvider.OPENAI)
    chosen = _deployed(
        chat_responder=ChatResponder.AGENT,
        llm_provider=LlmProvider.OPENAI,
        llm_model="some-model",
    )
    # No reserve by itself: the free one must never get the text of a real customer.
    assert (chosen.llm_main_model, chosen.llm_reserve_model) == ("some-model", None)


def test_the_investigation_asks_no_model_by_default() -> None:
    assert Settings(_env_file=None).investigation_model is InvestigationModel.OFF
    # The agent uses the same model settings and guards as the chat.
    agent = Settings(_env_file=None, investigation_model=InvestigationModel.AGENT)
    assert agent.chat_responder is ChatResponder.OFF
    assert agent.llm_main_model.endswith(":free")
    with pytest.raises(ValidationError, match="not allowed in production"):
        _deployed(app_env=AppEnv.PRODUCTION, investigation_model=InvestigationModel.AGENT)


def test_addresses_with_a_password_are_not_leaked_in_repr() -> None:
    settings = Settings(redis_url="redis://:made-up-password@redis:6379/0", _env_file=None)

    assert "fieldops:fieldops" not in repr(settings)
    assert "made-up-password" not in repr(settings)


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
            database_url=SecretStr("postgresql+psycopg://app:a-made-up-password@db/app"),
            redis_url=SecretStr("redis://:a-made-up-password@redis/0"),
            storage_folder=Path(Path(__file__).anchor) / "fieldops-files",
            cors_allowed_origins=["*"],
            _env_file=None,
        )


def _deployed(**values: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": AppEnv.PRODUCTION,
        "database_url": SecretStr("postgresql+psycopg://app:a-made-up-password@db/app"),
        "redis_url": SecretStr("redis://:a-made-up-password@redis/0"),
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


def test_the_fake_virus_scanner_is_only_for_development() -> None:
    assert Settings(_env_file=None).malware_scanner is MalwareScanner.OFF
    assert Settings(malware_scanner=MalwareScanner.FAKE, _env_file=None)
    for env in (AppEnv.STAGING, AppEnv.PRODUCTION):
        with pytest.raises(ValidationError, match="MALWARE_SCANNER=fake"):
            _deployed(app_env=env, malware_scanner=MalwareScanner.FAKE)


def test_a_server_may_use_clamav() -> None:
    settings = _deployed(malware_scanner=MalwareScanner.CLAMAV, clamav_host="clamav")
    assert (settings.clamav_host, settings.clamav_port) == ("clamav", 3310)
    assert settings.clamav_max_signature_days == 7


def test_the_fake_embedder_is_only_for_development() -> None:
    assert Settings(_env_file=None).embedder is EmbedderChoice.OFF
    for env in (AppEnv.STAGING, AppEnv.PRODUCTION):
        with pytest.raises(ValidationError, match="EMBEDDER=fake"):
            _deployed(app_env=env, embedder=EmbedderChoice.FAKE)


def test_emails_are_off_and_need_a_key_and_a_sender() -> None:
    settings = Settings(_env_file=None)
    assert settings.email_sender is EmailSenderChoice.OFF
    assert settings.email_only_to == []
    for values in ({}, {"resend_api_key": "made-up"}, {"email_from": "hello@example.test"}):
        with pytest.raises(ValidationError, match="needs RESEND_API_KEY and EMAIL_FROM") as refused:
            Settings(email_sender=EmailSenderChoice.RESEND, _env_file=None, **values)  # type: ignore[arg-type]
        assert "made-up" not in str(refused.value)


def test_a_server_logs_neither_more_nor_less_than_info() -> None:
    """DEBUG of a library holds whole requests. With WARNING, nobody sees who opened a file."""
    assert _deployed().log_level == "INFO"
    for level in ("DEBUG", "WARNING", "ERROR"):
        with pytest.raises(ValidationError, match="LOG_LEVEL must be INFO"):
            _deployed(log_level=level)


# --- Backups (ADR 0016) ---------------------------------------------------------------------


def test_backups_cannot_be_further_apart_than_the_loss_that_is_allowed() -> None:
    assert Settings(_env_file=None).backup_every_hours == 4
    with pytest.raises(ValidationError):
        Settings(backup_every_hours=5, _env_file=None)


def test_a_server_must_have_backups_and_a_computer_for_development_need_not(tmp_path: Path) -> None:
    assert not Settings(_env_file=None).expects_backups
    assert Settings(backup_folder=tmp_path, _env_file=None).expects_backups
    # The API and the workers of a server do not know where the backups are, and miss them anyway.
    server = Settings(_env_file=None).model_copy(update={"app_env": AppEnv.STAGING})
    assert server.backup_folder is None and server.expects_backups
