"""How the programs of a server start, and when they do not (ADR 0016)."""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.commands.start import BAD_SETTINGS, PROGRAMS, Watchdog, problems_with_settings
from app.config import NEEDS_CLERK, Program
from app.workers.jobs import Queue

LONG = "a-made-up-password"
GOOD = {
    "APP_ENV": "production",
    "DATABASE_URL": f"postgresql+psycopg://fieldops_app:{LONG}@127.0.0.1:1/fieldops",
    "REDIS_URL": f"redis://:{LONG}@127.0.0.1:1/0",
    "CLERK_ISSUER": "https://clerk.example.test",
    "CLERK_JWKS_URL": "https://clerk.example.test/.well-known/jwks.json",
    "CLERK_SECRET_KEY": "sk_live_made_up",
    "CLERK_AUTHORIZED_PARTIES": '["https://app.example.test"]',
    "FRONTEND_URL": "https://app.example.test",
    "CORS_ALLOWED_ORIGINS": '["https://app.example.test"]',
    "STORAGE_FOLDER": "/data/files",
}


@pytest.fixture
def environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    monkeypatch.chdir(tmp_path)  # Without the .env file of this computer.
    monkeypatch.setenv("PROGRAM", "")
    for name, value in GOOD.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def test_with_good_settings_everybody_starts(environment: pytest.MonkeyPatch) -> None:
    for program in Program:
        assert problems_with_settings(program) == []


@pytest.mark.parametrize(
    ("name", "value", "said"),
    [
        ("DATABASE_URL", None, "DATABASE_URL must be set"),
        ("DATABASE_URL", "postgresql+psycopg://app:short@db/app", "at least 16 characters"),
        ("DATABASE_URL", "postgresql+psycopg://app@db/app", "at least 16 characters"),
        ("REDIS_URL", None, "REDIS_URL needs a password"),
        ("REDIS_URL", "redis://redis:6379/0", "REDIS_URL needs a password"),
        ("REDIS_URL", "redis://:fieldops@redis:6379/0", "REDIS_URL needs a password"),
        ("CLERK_ISSUER", None, "CLERK_ISSUER and CLERK_JWKS_URL"),
        ("CLERK_SECRET_KEY", None, "CLERK_SECRET_KEY must be set"),
        ("CLERK_SECRET_KEY", "sk_test_made_up", "one for development"),
        ("FRONTEND_URL", None, "https origins"),
        ("STORAGE_FOLDER", None, "STORAGE_FOLDER"),
        ("LOG_LEVEL", "DEBUG", "LOG_LEVEL must be INFO"),
        ("DB_POOL_SIZE", "many", "DB_POOL_SIZE"),
        ("EMAIL_SENDER", "resend", "EMAIL_FROM"),
    ],
)
def test_a_missing_or_weak_setting_is_named(
    environment: pytest.MonkeyPatch, name: str, value: str | None, said: str
) -> None:
    if value is None:
        environment.delenv(name)
    else:
        environment.setenv(name, value)
    (problem,) = problems_with_settings(Program.API)
    assert said in problem
    for secret in (LONG, "sk_test_made_up", "short@"):
        assert secret not in problem


def test_only_who_needs_a_key_must_have_it(environment: pytest.MonkeyPatch) -> None:
    environment.delenv("CLERK_SECRET_KEY")
    without = {one for one in Program if not problems_with_settings(one)}
    assert without == set(Program) - NEEDS_CLERK
    assert Program.INGESTION in without

    environment.setenv("CLERK_SECRET_KEY", GOOD["CLERK_SECRET_KEY"])
    environment.setenv("EMAIL_SENDER", "resend")
    environment.setenv("EMAIL_FROM", "FieldOps <hello@fieldops.test>")
    assert [one for one in Program if problems_with_settings(one)] == [Program.GENERAL]


def test_every_queue_has_one_worker() -> None:
    served = [
        queue
        for command in PROGRAMS.values()
        if "-Q" in command
        for queue in command[command.index("-Q") + 1].split(",")
    ]
    assert sorted(served) == sorted(queue.value for queue in Queue)


def test_the_command_ends_and_says_why(environment: pytest.MonkeyPatch) -> None:
    environment.delenv("CLERK_SECRET_KEY")
    environment.setenv("PYTHONPATH", str(Path(__file__).parents[2]))

    def start(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - our own program
            [sys.executable, "-m", "app.commands.start", *arguments],
            capture_output=True,
            text=True,
            check=False,
        )

    done = start("api", "--check")
    assert done.returncode == BAD_SETTINGS
    assert done.stderr.splitlines() == [
        "The program 'api' was not started:",
        "  - CLERK_SECRET_KEY must be set.",
    ]
    assert start("ingestion", "--check").returncode == 0


# --- The watchdog -----------------------------------------------------------------------------

SLEEPS = [sys.executable, "-c", "import time; time.sleep(60)"]


def test_a_program_that_hangs_is_ended() -> None:
    answers = iter([True, True])
    dog = Watchdog(
        SLEEPS, check=lambda: next(answers, False), every_s=0.05, patience_s=0.2, first_answer_s=9
    )
    before = time.monotonic()
    assert dog.run() == 1
    assert time.monotonic() - before < 5


def test_a_slow_start_and_a_short_pause_are_no_reason() -> None:
    times: list[bool] = []

    def check() -> bool:
        times.append(True)
        return len(times) in (6, 9, 12)

    command = [sys.executable, "-c", "import time; time.sleep(1); raise SystemExit(5)"]
    dog = Watchdog(command, check=check, every_s=0.05, patience_s=5, first_answer_s=5)
    assert dog.run() == 5


def test_a_program_that_ends_by_itself_is_an_error() -> None:
    """Also with 0: nobody has asked it to end, so Docker has to start it again."""
    assert Watchdog([sys.executable, "-c", ""], check=lambda: True).run() == 1


def test_when_it_is_stopped_the_program_may_finish() -> None:
    command = [
        sys.executable,
        "-c",
        "import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, lambda *_: (time.sleep(0.5), sys.exit(0)))\n"
        "time.sleep(60)",
    ]
    # It answers nothing any more, and that is right now.
    dog = Watchdog(command, check=lambda: False, every_s=0.05, patience_s=0.1, first_answer_s=9)
    timer = threading.Timer(1, lambda: os.kill(os.getpid(), signal.SIGTERM))
    timer.start()
    try:
        assert dog.run() == 0
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.default_int_handler)
