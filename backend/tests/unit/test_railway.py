"""All programs in one container, for Railway (ADR 0018)."""

import os
import re
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

from app.commands.railway import (
    _KEYS,
    REQUIRED,
    Programs,
    commands,
    environment_of,
    main,
    problems,
)
from app.commands.start import PROGRAMS
from app.config import Program
from app.workers.jobs import Queue

ROOT = Path(__file__).resolve().parents[3]
LONG = "aMadeUpPassword1"
GIVEN = {
    "PATH": "/app/venv/bin",
    "APP_VERSION": "unknown",
    "RAILWAY_GIT_COMMIT_SHA": "0123456789abcdef",
    "DOMAIN": "try.example.test",
    "CLERK_ISSUER": "https://clerk.example.test/",
    "CLERK_SECRET_KEY": "sk_test_made_up",
    "OWNER_PASSWORD": f"{LONG}owner",
    "APP_PASSWORD": f"{LONG}app",
    "BACKUP_PASSWORD": f"{LONG}backup",
    "REDIS_PASSWORD": f"{LONG}redis",
    "BACKUP_KEY": "made-up-key",
    # The folder of the container is no absolute path on Windows, where the tests run too.
    "STORAGE_FOLDER": Path(__file__).anchor + "fieldops-files",
    "CHAT_RESPONDER": "agent",
    "INVESTIGATION_MODEL": "agent",
    "LLM_PROVIDER": "xkiro",
    "XKIRO_API_KEY": "made-up-xkiro",
    "EMAIL_SENDER": "resend",
    "EMAIL_FROM": "FieldOps <hello@fieldops.test>",
    "RESEND_API_KEY": "made-up-resend",
}


@pytest.fixture(autouse=True)
def without_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)


def test_everything_can_be_on() -> None:
    assert problems(GIVEN) == []


def test_what_is_missing_is_named() -> None:
    assert problems({}) == [f"{name} must be set" for name in REQUIRED]
    assert problems({**GIVEN, "CLERK_SECRET_KEY": ""}) == ["CLERK_SECRET_KEY must be set"]
    (weak,) = problems({**GIVEN, "REDIS_PASSWORD": "short"})
    assert "REDIS_URL needs a password" in weak
    assert "short" not in weak


def test_production_refuses_the_free_models_here_too() -> None:
    found = problems({**GIVEN, "APP_ENV": "production", "CLERK_SECRET_KEY": "sk_live_made_up"})
    assert any("not allowed in production" in one for one in found)


def test_each_program_gets_only_its_own_secrets() -> None:
    compose = yaml.safe_load((ROOT / "infra/server/compose.yml").read_text(encoding="utf-8"))
    for name, service in compose["services"].items():
        found = (service.get("environment") or {}).get("PROGRAM")
        if found is None:
            continue
        program = Program(found)
        made = environment_of(program, GIVEN | {"OPENAI_API_KEY": "made-up-openai"})
        on_a_server = {one if isinstance(one, str) else one["source"] for one in service["secrets"]}
        for key in ("CLERK_SECRET_KEY", "RESEND_API_KEY", "OPENAI_API_KEY"):
            assert (key in made) == (key.lower() in on_a_server), (name, key)
        # The other provider of a model.
        assert ("XKIRO_API_KEY" in made) == ("OPENAI_API_KEY" in made)
        assert ("BACKUP_KEY_FILE" in made) == ("backup_key" in on_a_server), name
        (user,) = (one.removesuffix("_database_url") for one in on_a_server if "database" in one)
        assert f"//fieldops_{user}:{LONG}{user}@" in made["DATABASE_URL"]
        values = " ".join(made.values())
        for other in {"owner", "app", "backup"} - {user}:
            assert f"{LONG}{other}" not in values
        assert "made-up-key" not in values


def test_what_is_set_by_hand_counts_more() -> None:
    made = environment_of(Program.API, GIVEN)
    assert made["APP_ENV"] == "staging"
    assert made["APP_VERSION"] == "0123456789ab"
    assert made["CLERK_JWKS_URL"] == "https://clerk.example.test/.well-known/jwks.json"
    assert environment_of(Program.API, {**GIVEN, "EMBEDDER": "off"})["EMBEDDER"] == "off"


@pytest.mark.parametrize("mode", [{}, {"RAILWAY_MODE": ""}, {"RAILWAY_MODE": "full"}])
def test_without_the_demo_everything_runs(mode: dict[str, str]) -> None:
    found = commands(GIVEN | mode)
    assert list(found) == [program.value for program in PROGRAMS]
    for program in PROGRAMS:
        command, environment = found[program.value]
        assert command == [sys.executable, "-m", "app.commands.start", program.value]
        assert environment == environment_of(program, GIVEN | mode)
        assert environment["EMBEDDER"] == "local"


def test_the_demo_has_one_worker_for_every_queue() -> None:
    given = GIVEN | {"RAILWAY_MODE": "demo", "EMBEDDER": "local"}
    assert problems(given) == []
    found = commands(given)
    assert list(found) == ["api", "worker", "dispatcher"]
    command, environment = found["worker"]
    assert set(command[command.index("-Q") + 1].split(",")) == {queue.value for queue in Queue}
    assert "--beat" in command
    for key in ("CLERK_SECRET_KEY", "RESEND_API_KEY", "XKIRO_API_KEY"):
        assert environment[key] == GIVEN[key]
    assert all(one["EMBEDDER"] == "off" for _, one in found.values())
    values = " ".join(environment.values())
    assert f"{LONG}owner" not in values
    assert f"{LONG}backup" not in values


def test_another_mode_starts_nothing() -> None:
    assert problems(GIVEN | {"RAILWAY_MODE": "Demo"}) == ["RAILWAY_MODE must be full or demo"]


def test_an_unknown_command_starts_nothing() -> None:
    assert main([]) == 2
    assert main(["run"]) == 2


def test_a_program_that_ends_is_started_again(tmp_path: Path) -> None:
    notes = tmp_path / "notes"
    ends = f"open({str(notes)!r}, 'a').write('x')"
    environment = dict(os.environ)
    programs = Programs(
        {
            "short": ([sys.executable, "-c", ends], environment),
            "long": ([sys.executable, "-c", "import time; time.sleep(60)"], environment),
        },
        user=None,
        pause_s=0.05,
        patience_s=5,
    )
    codes: list[int] = []
    runs = threading.Thread(target=lambda: codes.append(programs.run()))
    runs.start()
    until = time.monotonic() + 20
    while not (notes.exists() and len(notes.read_text()) >= 2) and time.monotonic() < until:
        time.sleep(0.05)
    programs.stop()
    runs.join(20)
    assert codes == [0]
    assert len(notes.read_text()) >= 2


# --- The files of infra/railway -------------------------------------------------------------------


def _text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _about_api_and_pages(path: str) -> list[str]:
    """From the headers for the API to the end, without comments."""
    text = _text(path)
    text = text[text.index("limit_req zone=") :]
    lines = [line.strip() for line in text.splitlines()]
    return [one for one in lines if one and not one.startswith(("#", "proxy_next_upstream"))]


def test_the_proxy_treats_requests_as_the_one_of_a_server() -> None:
    assert _about_api_and_pages("infra/railway/web/nginx.conf") == _about_api_and_pages(
        "infra/server/web/nginx.conf"
    )


def test_the_images_are_those_of_a_server() -> None:
    allowed = set(re.findall(r"\| `([\w./-]+:[\w.-]+)` \|", _text("CLAUDE.md")))
    files = sorted((ROOT / "infra/railway").glob("*.Dockerfile"))
    assert [one.name.split(".")[0] for one in files] == [
        "app",
        "clamav",
        "postgres",
        "redis",
        "web",
    ]
    for file in files:
        named = re.findall(r"^FROM (\S+)", file.read_text(encoding="utf-8"), re.M)
        assert named and set(named) <= allowed, file.name


def _steps(path: str) -> str:
    """From the first image to the end, without the secret that Railway refuses."""
    text = _text(path)
    text = text[text.index("\nFROM ") :]
    return re.sub(
        r"RUN --mount=type=secret,\S+ \\\n +if \[ -s /run/ca\.pem \].*\\\n +", "RUN ", text
    )


def test_the_image_of_the_backend_is_the_one_of_a_server() -> None:
    ours = "infra/railway/app.Dockerfile"
    theirs = "infra/server/app.Dockerfile"
    assert "--mount=" not in _text(ours)[_text(ours).index("\nFROM ") :]
    assert _steps(ours) == _steps(theirs)
    assert _text(f"{ours}.dockerignore") == _text(f"{theirs}.dockerignore")


def test_the_guide_names_every_variable_that_is_needed() -> None:
    guide = _text("guides/deploy-on-railway.md")
    for name in (*REQUIRED, *_KEYS, "RAILWAY_RUN_UID", "RAILWAY_DOCKERFILE_PATH"):
        assert name in guide, name
