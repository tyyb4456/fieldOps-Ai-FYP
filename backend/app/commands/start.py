"""``python -m app.commands.start api``: how a container of a server starts
its program (ADR 0016).

It is a program of its own, and not one of ``app.commands``: those need good settings already when
they are imported.

First it looks at the settings of this one program, and at its user of the database. When something
is missing or weak, nothing is started, and it says what. ``--check`` only looks.

Then the program takes the place of this one. Only the API gets a watchdog: Docker starts a program
again that has ended, but it does nothing about one that hangs.
"""

import argparse
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from http.client import HTTPConnection, HTTPException

from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from app.config import Program, Settings
from app.infrastructure.database.rights import APP, can_switch_off_the_audit
from app.infrastructure.observability.logging import configure_logging

logger = logging.getLogger("app.commands.start")

PORT = 8000
# sysexits.h: something in the configuration is wrong.
BAD_SETTINGS = 78

_PYTHON = (sys.executable, "-m")
_CELERY = (*_PYTHON, "celery", "--quiet", "-A", "app.workers.celery_app")
# Each queue has one worker, so there is nobody to talk to.
_ALONE = ("--without-gossip", "--without-mingle", "--without-heartbeat")


def _worker(queues: str, at_once: int, name: str) -> tuple[str, ...]:
    return (
        *(*_CELERY, "worker", "-Q", queues, "--concurrency", str(at_once)),
        *("-n", f"{name}@%h", *_ALONE),
    )


PROGRAMS: dict[Program, tuple[str, ...]] = {
    Program.API: (
        *(*_PYTHON, "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", str(PORT)),  # noqa: S104 - of a container that only the proxy can reach
        # The proxy uses each connection once. When that changes, this must be longer than its own.
        *("--timeout-keep-alive", "75"),
        # The app has a line of its own for each request, without an address.
        *("--no-access-log", "--log-level", "warning", "--no-server-header"),
        *("--no-proxy-headers", "--timeout-graceful-shutdown", "130"),
    ),
    Program.GENERAL: _worker("general,notifications", 2, "general"),
    Program.WORKFLOW: _worker("workflow", 2, "workflow"),
    Program.INGESTION: _worker("ingestion", 1, "ingestion"),
    Program.DISPATCHER: (*_PYTHON, "app.commands", "dispatch-outbox", "--watch"),
    Program.BEAT: (*_CELERY, "beat"),
    Program.BACKUP: (*_PYTHON, "app.commands", "backup", "--watch"),
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.commands.start")
    parser.add_argument("program", type=Program, choices=list(Program))
    parser.add_argument(
        "--check", action="store_true", help="only look at its settings, and start nothing"
    )
    return parser


def problems_with_settings(program: Program) -> list[str]:
    """Each with the name of the setting, and never with its value."""
    os.environ["PROGRAM"] = program.value
    try:
        Settings()
    except ValidationError as error:
        found = []
        for one in error.errors(include_url=False, include_input=False, include_context=False):
            name = ".".join(str(part) for part in one["loc"]).upper()
            what = one["msg"].removeprefix("Value error, ")
            found.append(f"{name}: {what}" if name else what)
        return found
    return []


def _problem_with_the_user(settings: Settings) -> str | None:
    """A database that is away is no reason to stop: every program waits for it."""
    engine = create_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
        connect_args={"connect_timeout": settings.db_connect_timeout_s},
    )
    try:
        with engine.connect() as connection:
            if can_switch_off_the_audit(connection):
                return (
                    "DATABASE_URL: this user could switch off the protection of the audit. The"
                    f" programs of a server must use {APP}"
                )
    except OperationalError:
        logger.warning("the database could not be asked at the start")
    finally:
        engine.dispose()
    return None


def start(arguments: Sequence[str]) -> int:
    """Returns the exit code, when it returns at all."""
    options = _parser().parse_args(arguments)
    program: Program = options.program
    found = problems_with_settings(program)
    if not found:
        settings = Settings()
        configure_logging(
            level="INFO",
            env=settings.app_env.value,
            include_exception_messages=settings.logs_error_texts,
        )
        if settings.is_deployed and not options.check:
            found = [one for one in [_problem_with_the_user(settings)] if one]
    if found:
        print(f"The program '{program}' was not started:", file=sys.stderr)
        for one in found:
            print(f"  - {one}.", file=sys.stderr)
        return BAD_SETTINGS
    if options.check:
        return 0
    if program not in PROGRAMS:
        print(f"'{program}' is started by hand.", file=sys.stderr)
        return 2
    if program is Program.API:
        return Watchdog(PROGRAMS[program]).run()
    os.execv(sys.executable, PROGRAMS[program])  # noqa: S606 - our own programs


def is_alive() -> bool:
    """Only ``/health/live``. It needs no database, so an API that waits for it is left alone."""
    connection = HTTPConnection("127.0.0.1", PORT, timeout=5)
    try:
        connection.request("GET", "/health/live")
        return connection.getresponse().status == 200
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


class Watchdog:
    """Starts the API and asks it whether it is there. When it has said nothing for half a minute,
    both end, and Docker starts them again."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        check: Callable[[], bool] = is_alive,
        every_s: float = 5,
        patience_s: float = 30,
        first_answer_s: float = 90,
    ) -> None:
        self._command = command
        self._check = check
        self._every_s = every_s
        self._patience_s = patience_s
        # The start needs some seconds, and more on a busy server.
        self._first_answer_s = first_answer_s
        self._is_stopping = False

    def run(self) -> int:
        program = subprocess.Popen(self._command)  # noqa: S603 - our own program

        def stop(*_: object) -> None:
            """From here on the API answers what it has begun, for as long as Docker allows."""
            self._is_stopping = True
            program.terminate()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        ends = time.monotonic() + self._first_answer_s
        while True:
            try:
                code = program.wait(self._every_s)
            except subprocess.TimeoutExpired:
                pass
            else:
                return 0 if self._is_stopping else (code or 1)
            if self._is_stopping:
                continue
            if self._check():
                ends = time.monotonic() + self._patience_s
            elif time.monotonic() > ends:
                logger.error("the program hangs, and is ended")
                program.kill()
                program.wait()
                return 1


if __name__ == "__main__":
    raise SystemExit(start(sys.argv[1:]))
