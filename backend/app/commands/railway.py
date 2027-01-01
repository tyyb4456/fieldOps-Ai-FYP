"""``python -m app.commands.railway start``: all programs of the backend in one container, for
Railway (ADR 0018).

At Railway a volume belongs to one service, and the API and the workers need the same files. So one
container has all of them there. A server with ``infra/server`` does not use this file: it has a
container for each program, and that is safer.

It is the first process of the container and starts as root, because a volume of Railway belongs to
root. It prepares the folders, changes the database for this version, and starts each program as an
ordinary user, with only the secrets that this program needs. A program that ends is started again.

With ``RAILWAY_MODE=demo`` it needs much less memory: one worker for all queues, with beat in it, no
backups, and no search in manuals. Without it, everything runs.

``python -m app.commands.railway run state`` is for a person: a command of ``app.commands`` with the
same settings.
"""

import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import quote

import psycopg

from app.commands.start import BAD_SETTINGS, PROGRAMS, _worker, problems_with_settings
from app.config import NEEDS_CLERK, NEEDS_RESEND, Program, Settings
from app.infrastructure.database.migrations import current_revision, newest_revision
from app.infrastructure.database.rights import APP, BACKUP, OWNER

# The user of the image (infra/server/app.Dockerfile).
USER = 10001
# Where the volume of Railway is.
DATA = Path("/data")
BACKUP_KEY_FILE = Path("/run/fieldops/backup_key")

NEEDS_MODEL = frozenset({Program.API, Program.WORKFLOW})
NEEDS_BACKUPS = frozenset({Program.BACKUP, Program.COMMANDS, Program.OWNER})
# Who gets which key. The same as the secrets in infra/server/compose.yml.
_KEYS = {
    "CLERK_SECRET_KEY": NEEDS_CLERK,
    "RESEND_API_KEY": NEEDS_RESEND,
    "OPENAI_API_KEY": NEEDS_MODEL,
    "XKIRO_API_KEY": NEEDS_MODEL,
}
_PASSWORDS = {"OWNER_PASSWORD": OWNER, "APP_PASSWORD": APP, "BACKUP_PASSWORD": BACKUP}
REQUIRED = ("DOMAIN", "CLERK_ISSUER", *_PASSWORDS, "REDIS_PASSWORD", "BACKUP_KEY")

# Each program loads the same 200 MB, so the demo has as few as possible. Threads and not processes,
# for the same reason. A test looks that no queue is missing.
_DEMO_WORKER = (
    *_worker("general,notifications,workflow,ingestion", 3, "demo"),
    *("--pool", "threads", "--beat"),
)

# Railway kills everything after RAILWAY_DEPLOYMENT_DRAINING_SECONDS, which must be a little longer.
_PATIENCE_S = 130.0
_PAUSE_S = 5.0
_DATABASE_COMES_S = 180.0


def missing(given: Mapping[str, str]) -> list[str]:
    return [name for name in REQUIRED if not given.get(name)]


def is_demo(given: Mapping[str, str]) -> bool:
    return given.get("RAILWAY_MODE", "") == "demo"


def environment_of(program: Program, given: Mapping[str, str]) -> dict[str, str]:
    """The variables of Railway, as this one program should see them."""
    secret = {*_KEYS, *_PASSWORDS, "REDIS_PASSWORD", "BACKUP_KEY"}
    made = {name: value for name, value in given.items() if name not in secret}

    origin = f"https://{given['DOMAIN']}"
    issuer = given["CLERK_ISSUER"].rstrip("/")
    defaults = {
        "APP_ENV": "staging",
        "APP_VERSION": given.get("RAILWAY_GIT_COMMIT_SHA", "unknown")[:12],
        "FRONTEND_URL": origin,
        "CORS_ALLOWED_ORIGINS": f'["{origin}"]',
        "CLERK_AUTHORIZED_PARTIES": f'["{origin}"]',
        "CLERK_JWKS_URL": f"{issuer}/.well-known/jwks.json",
        "STORAGE_FOLDER": str(DATA / "files" / "current"),
        "EMBEDDER": "local",
        "EMBEDDING_MODELS_FOLDER": str(DATA / "models"),
        "MALWARE_SCANNER": "clamav",
        "CLAMAV_HOST": "clamav.railway.internal",
    }
    for name, value in defaults.items():
        # The image has APP_VERSION=unknown.
        if made.get(name, "") in ("", "unknown"):
            made[name] = value

    if is_demo(given):
        made["EMBEDDER"] = "off"
        # With threads, the C library keeps much memory that nobody uses.
        made["MALLOC_ARENA_MAX"] = "2"

    user = {Program.OWNER: "OWNER_PASSWORD", Program.BACKUP: "BACKUP_PASSWORD"}.get(
        program, "APP_PASSWORD"
    )
    postgres = given.get("POSTGRES_HOST") or "postgres.railway.internal"
    redis = given.get("REDIS_HOST") or "redis.railway.internal"
    made["DATABASE_URL"] = (
        f"postgresql+psycopg://{_PASSWORDS[user]}:{quote(given[user], safe='')}"
        f"@{postgres}:5432/fieldops"
    )
    made["REDIS_URL"] = f"redis://:{quote(given['REDIS_PASSWORD'], safe='')}@{redis}:6379/0"
    made["PROGRAM"] = program.value
    for name, who in _KEYS.items():
        if program in who and given.get(name):
            made[name] = given[name]
    if program in NEEDS_BACKUPS:
        made["BACKUP_FOLDER"] = str(DATA / "backups")
        made["BACKUP_KEY_FILE"] = str(BACKUP_KEY_FILE)
    return made


def _use(environment: Mapping[str, str]) -> None:
    os.environ.clear()
    os.environ.update(environment)


def problems(given: Mapping[str, str]) -> list[str]:
    """Each with the name of the setting, and never with its value."""
    if names := missing(given):
        return [f"{name} must be set" for name in names]
    if given.get("RAILWAY_MODE", "") not in ("", "full", "demo"):
        return ["RAILWAY_MODE must be full or demo"]
    found: list[str] = []
    before = dict(os.environ)
    try:
        for program in (*PROGRAMS, Program.COMMANDS, Program.OWNER):
            _use(environment_of(program, given))
            found += [one for one in problems_with_settings(program) if one not in found]
    finally:
        _use(before)
    return found


def commands(given: Mapping[str, str]) -> dict[str, tuple[Sequence[str], Mapping[str, str]]]:
    """What runs all the time, each with its own variables."""

    def one(program: Program) -> tuple[Sequence[str], Mapping[str, str]]:
        command = [sys.executable, "-m", "app.commands.start", program.value]
        return command, environment_of(program, given)

    if not is_demo(given):
        return {program.value: one(program) for program in PROGRAMS}
    # It does the work of all workers, so it needs the keys of all.
    everything = environment_of(Program.WORKFLOW, given) | environment_of(Program.GENERAL, given)
    return {
        Program.API.value: one(Program.API),
        "worker": (_DEMO_WORKER, everything),
        Program.DISPATCHER.value: one(Program.DISPATCHER),
    }


def _say(text: str) -> None:
    print(f"railway: {text}", file=sys.stderr, flush=True)


def _prepare_folders(key: str) -> None:
    for folder in (DATA / "files", DATA / "backups", DATA / "models"):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.chown(folder, USER, USER)
    BACKUP_KEY_FILE.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    BACKUP_KEY_FILE.unlink(missing_ok=True)
    BACKUP_KEY_FILE.touch(mode=0o600)
    BACKUP_KEY_FILE.write_text(f"{key.strip()}\n", encoding="ascii")
    shutil.chown(BACKUP_KEY_FILE, USER, USER)


def _command(program: Program, given: Mapping[str, str], *words: str) -> int:
    done = subprocess.run(  # noqa: S603 - our own program
        [sys.executable, "-m", "app.commands", *words],
        env=environment_of(program, given),
        user=USER,
        group=USER,
        extra_groups=[],
        check=False,
    )
    return done.returncode


def _wait_for_the_database(given: Mapping[str, str]) -> bool:
    url = environment_of(Program.OWNER, given)["DATABASE_URL"].replace("+psycopg", "", 1)
    ends = time.monotonic() + _DATABASE_COMES_S
    while True:
        try:
            psycopg.connect(url, connect_timeout=5).close()
            return True
        except psycopg.OperationalError:
            if time.monotonic() > ends:
                return False
            time.sleep(3)


def _prepare_the_database(given: Mapping[str, str]) -> bool:
    """No other copy of the app runs meanwhile: a service with a volume never has two."""
    if not _wait_for_the_database(given):
        _say("PostgreSQL does not answer, or OWNER_PASSWORD is not the one of its first start")
        return False
    before = dict(os.environ)
    try:
        _use(environment_of(Program.OWNER, given))
        settings = Settings()
        is_behind = current_revision(settings) not in (None, newest_revision(settings))
    finally:
        _use(before)
    if is_behind:
        _say("a backup before the database is changed")
        if _command(Program.BACKUP, given, "backup", "--before-release") != 0:
            return False
    return _command(Program.OWNER, given, "migrate") == 0


class Programs:
    """What Docker does on a server: a program that ends is started again."""

    def __init__(
        self,
        commands: Mapping[str, tuple[Sequence[str], Mapping[str, str]]],
        *,
        user: int | None = USER,
        pause_s: float = _PAUSE_S,
        patience_s: float = _PATIENCE_S,
    ) -> None:
        self._commands = commands
        self._user = user
        self._pause_s = pause_s
        self._patience_s = patience_s
        self._running: dict[str, subprocess.Popen[bytes]] = {}
        self._again_at: dict[str, float] = {}
        self._is_stopping = False

    def stop(self, *_: object) -> None:
        self._is_stopping = True

    def _start(self, name: str) -> None:
        command, environment = self._commands[name]
        self._running[name] = subprocess.Popen(  # noqa: S603 - our own programs
            command,
            env=environment,
            user=self._user,
            group=self._user,
            extra_groups=None if self._user is None else [],
        )

    def run(self) -> int:
        for name in self._commands:
            self._start(name)
        while not self._is_stopping:
            now = time.monotonic()
            for name, program in list(self._running.items()):
                code = program.poll()
                if code is not None:
                    _say(f"{name} has ended with {code}, and is started again")
                    del self._running[name]
                    self._again_at[name] = now + self._pause_s
            for name, at in list(self._again_at.items()):
                if now >= at:
                    del self._again_at[name]
                    self._start(name)
            time.sleep(min(0.5, self._pause_s))
        self._end_all()
        return 0

    def _end_all(self) -> None:
        for program in self._running.values():
            program.terminate()
        ends = time.monotonic() + self._patience_s
        for name, program in self._running.items():
            try:
                program.wait(max(0.0, ends - time.monotonic()))
            except subprocess.TimeoutExpired:
                _say(f"{name} did not end in time")
                program.kill()
                program.wait()


def start(given: Mapping[str, str]) -> int:
    if found := problems(given):
        _say("nothing was started:")
        for one in found:
            print(f"  - {one}.", file=sys.stderr, flush=True)
        return BAD_SETTINGS
    try:
        _prepare_folders(given["BACKUP_KEY"])
    except PermissionError:
        _say("this user may not prepare /data. At Railway, RAILWAY_RUN_UID must be 0")
        return BAD_SETTINGS
    if not _prepare_the_database(given):
        return 1
    is_local = environment_of(Program.COMMANDS, given)["EMBEDDER"] == "local"
    if is_local and _command(Program.COMMANDS, given, "fetch-embedding-model") != 0:
        return 1
    everything = commands(given)
    programs = Programs(everything)
    signal.signal(signal.SIGTERM, programs.stop)
    signal.signal(signal.SIGINT, programs.stop)
    _say(f"starts {', '.join(everything)}")
    return programs.run()


def main(arguments: Sequence[str]) -> int:
    given = dict(os.environ)
    if arguments == ["start"]:
        return start(given)
    if len(arguments) > 1 and arguments[0] == "run":
        if names := missing(given):
            _say(f"missing here: {', '.join(names)}")
            return BAD_SETTINGS
        return _command(Program.COMMANDS, given, *arguments[1:])
    print("python -m app.commands.railway start, or: run COMMAND [...]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
