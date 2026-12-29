"""A whole server that a test may break: the real programs, and a PostgreSQL of its own.

- PostgreSQL runs in a container that only this test uses, so it can be killed, frozen or filled.
- The API, the dispatcher and the workers are programs, as the README starts them.
- Redis is the one of this computer, with a number that nobody else uses, behind a proxy.
- What beat does is done by the test (``regular_jobs``), because nobody waits for 10 minutes.

``time_passes`` makes everything in the database older, so a test need not wait either.
"""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
import redis
from alembic import command
from psycopg.errors import DeadlockDetected, LockNotAvailable
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.commands.demo import seed_demo
from app.config import AppEnv, Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.external_services.resend_client import ResendClient
from app.infrastructure.scanners import FakeScanner
from app.workers.jobs import REGULAR_JOBS, Queue, Services
from app.workers.workflow import LIFECYCLE_EVENTS
from tests.clerk import FakeKeyServer, SigningKey, claims, key_server, sign
from tests.integration.databases import BACKEND_DIR, alembic_config
from tests.integration.proof.conftest import START_SECONDS, WINDOWS
from tests.integration.proof.post_office import Detour, PostOffice
from tests.integration.proof.proxy import TcpProxy
from tests.integration.signin import FakeClerk

IMAGE = "pgvector/pgvector:pg17"
# Two houses at the same time need two numbers, because each of them empties its own.
REDIS_NUMBER = int(os.environ.get("HOUSE_REDIS_NUMBER", "9"))
QUEUES = ",".join(queue.value for queue in Queue)
# Its name, what is in it, and its type.
File = tuple[str, bytes, str]


def _docker(*arguments: str, check: bool = True) -> str:
    done = subprocess.run(  # noqa: S603
        ["docker", *arguments],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if check and done.returncode:
        raise RuntimeError(f"docker {arguments[0]}: {done.stderr[-500:]}")
    return done.stdout.strip()


def _free_port() -> int:
    with socket.socket() as one:
        one.bind(("127.0.0.1", 0))
        port: int = one.getsockname()[1]
        return port


@dataclass
class Postgres:
    """``size_mb``: on a disk in memory that can become full. It must not be killed then, because
    this disk ends with the container."""

    size_mb: int | None = None
    port: int = field(default_factory=_free_port)
    name: str = field(default_factory=lambda: f"fieldops-house-{uuid4().hex[:8]}")

    def begin(self) -> None:
        disk = (
            []
            if self.size_mb is None
            else ["--tmpfs", f"/var/lib/postgresql/data:size={self.size_mb}m"]
        )
        _docker(
            *("run", "-d", "--name", self.name, "-p", f"127.0.0.1:{self.port}:5432"),
            *("-e", "POSTGRES_USER=fieldops", "-e", "POSTGRES_PASSWORD=fieldops"),
            *("-e", "POSTGRES_DB=fieldops", *disk, IMAGE),
        )
        self.wait()

    @property
    def url(self) -> str:
        return f"postgresql+psycopg://fieldops:fieldops@127.0.0.1:{self.port}/fieldops"

    def wait(self) -> None:
        """The first start has a second server for the setup, which only listens inside."""
        engine = create_engine(self.url, poolclass=NullPool, connect_args={"connect_timeout": 2})
        for _ in range(300):
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                return
            except OperationalError:
                time.sleep(0.2)
        raise AssertionError(_docker("logs", "--tail", "30", self.name))

    def kill(self) -> None:
        """Without a goodbye, as when somebody pulls the plug."""
        _docker("kill", self.name)

    def start_again(self) -> None:
        _docker("start", self.name)
        self.wait()

    def freeze(self) -> None:
        _docker("pause", self.name)

    def go_on(self) -> None:
        _docker("unpause", self.name)

    def fill_the_disk(self) -> None:
        big = "/var/lib/postgresql/data/ballast"
        _docker("exec", self.name, "sh", "-c", f"cat /dev/zero > {big}", check=False)

    def make_space(self) -> None:
        _docker("exec", self.name, "rm", "/var/lib/postgresql/data/ballast")

    def deadlocks_of_the_app(self) -> list[str]:
        """What PostgreSQL says about two programs that waited for each other. When a test makes
        everything older, it waits for everybody, and that says nothing about the app."""
        done = subprocess.run(  # noqa: S603
            ["docker", "logs", self.name],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        lines = done.stderr.splitlines()
        found = [
            "\n".join(lines[at : at + 12])
            for at, line in enumerate(lines)
            if "deadlock detected" in line
        ]
        return [one for one in found if "make_interval(mins" not in one]

    def end(self) -> None:
        _docker("rm", "-f", "-v", self.name, check=False)


@dataclass
class House:
    postgres: Postgres
    folder: Path
    settings: Settings
    redis_proxy: TcpProxy
    post: PostOffice
    key: SigningKey
    keys: FakeKeyServer
    engine: Engine
    factory: sessionmaker[Session]
    programs: dict[str, subprocess.Popen[bytes]] = field(default_factory=dict)
    api_port: int = field(default_factory=_free_port)
    more: dict[str, str] = field(default_factory=dict)
    mistakes: list[str] = field(default_factory=list)

    # --- The programs -----------------------------------------------------------------------

    def _environment(self, extra: dict[str, str]) -> dict[str, str]:
        return {
            **{name: one for name, one in os.environ.items() if name not in _NOT_FROM_OUTSIDE},
            "PYTHONPATH": str(BACKEND_DIR),
            "PYTHONUNBUFFERED": "1",
            "APP_ENV": "test",
            "LOG_LEVEL": "INFO",
            "DATABASE_URL": self.postgres.url,
            "REDIS_URL": f"redis://127.0.0.1:{self.redis_proxy.port}/{REDIS_NUMBER}",
            "STORAGE_FOLDER": str(self.settings.storage_folder),
            "INVESTIGATION_MODEL": "off",
            "CHAT_RESPONDER": "stand_in",
            "EMAIL_SENDER": "off",
            "MALWARE_SCANNER": "fake",
            # A few people do the work of many here.
            **dict.fromkeys(_LIMITS, "1000000"),
            "WORKFLOW_LEASE_SECONDS": "6",
            "WORKFLOW_STALL_SECONDS": "10",
            "HOUSE_KEYS": self.keys.url,
            "PROOF_KEYPREFIX": "",
            "PROOF_VISIBILITY_TIMEOUT": "5",
            "PROOF_POST_URL": self.post.url,
            "PROOF_FAULT_MARKER": str(self.folder / "fault-fired"),
            **self.more,
            **extra,
        }

    def _start(self, name: str, arguments: Sequence[str], ready: str, **extra: str) -> None:
        path = self.folder / f"{name}.log"
        # Everything that a program with this name has ever said.
        before = path.stat().st_size if path.exists() else 0
        with path.open("ab") as log:
            # In a folder without an .env file.
            program = subprocess.Popen(  # noqa: S603 - our own programs
                [sys.executable, "-m", *arguments],
                cwd=self.folder,
                env=self._environment(extra),
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=not WINDOWS,
            )
        self.programs[name] = program
        self.wait(
            lambda: ready in self.log(name)[before:] or program.poll() is not None,
            f"{name} started",
            START_SECONDS,
        )

    def api(self, **extra: str) -> None:
        """Returns when it answers."""
        name, path = "api", self.folder / "api.log"
        with path.open("ab") as log:
            self.programs[name] = subprocess.Popen(  # noqa: S603 - our own program
                [sys.executable, "-m", "tests.integration.failures.programs", str(self.api_port)],
                cwd=self.folder,
                env=self._environment(extra),
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=not WINDOWS,
            )

        def answers() -> bool:
            with contextlib.suppress(httpx2.TransportError):
                return httpx2.get(f"{self.address}/health/live", timeout=2).status_code == 200
            return False

        self.wait(answers, "the API answers", START_SECONDS)

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self.api_port}"

    def dispatcher(self) -> None:
        self._start("dispatcher", ["app.commands", "dispatch-outbox", "--watch"], "has started")

    def worker(self, name: str = "worker", queues: str = QUEUES, **extra: str) -> None:
        self._start(
            name,
            [
                *("celery", "-A", "tests.integration.proof.worker_app", "worker"),
                *("-P", "solo" if WINDOWS else "prefork", "-c", "2", "-Q", queues),
                *("-n", f"{name}-{uuid4().hex[:6]}@%h", "-l", "INFO"),
                *("--without-gossip", "--without-mingle", "--without-heartbeat"),
            ],
            " ready.",
            **extra,
        )

    def everything(self) -> None:
        self.api()
        self.dispatcher()
        self.worker()

    def kill(self, name: str) -> None:
        program = self.programs.pop(name)
        if program.poll() is None:
            if sys.platform == "win32":
                program.kill()
            else:
                os.killpg(program.pid, signal.SIGKILL)
        program.wait(20)

    def has_ended(self, name: str) -> int | None:
        return self.programs[name].poll()

    def nobody_has_ended(self) -> None:
        """Whatever was away: a program waits for it, and does not give up."""
        ended = [name for name, program in self.programs.items() if program.poll() is not None]
        assert not ended, "\n".join(f"{name}\n{self.log(name)[-3000:]}" for name in ended)

    def fault_has_fired(self) -> bool:
        return (self.folder / "fault-fired").exists()

    def until_done(self, check: Callable[[], object], what: str, seconds: float = 90) -> None:
        """Time passes, and the regular jobs look for what was lost."""
        end = time.monotonic() + seconds
        while not check():
            self.nobody_has_ended()
            assert time.monotonic() < end, f"{what}\n{self.log('worker')[-3000:]}"
            self.time_passes(minutes=40)
            self.regular_jobs()
            time.sleep(1)

    def log(self, name: str) -> str:
        path = self.folder / f"{name}.log"
        return path.read_text(errors="replace") if path.exists() else ""

    def errors(self) -> list[str]:
        """What the programs have logged as an error, without the texts of the errors."""
        found = []
        for path in self.folder.glob("*.log"):
            for line in path.read_text(errors="replace").splitlines():
                if line.startswith("{") and '"level": "ERROR"' in line:
                    entry = json.loads(line)
                    found.append(f"{path.stem}: {entry['message']} {entry.get('error_type', '')}")
        return found

    def wait[T](self, check: Callable[[], T | None], what: str, seconds: float = 60) -> T:
        end = time.monotonic() + seconds
        while not (value := check()):
            if time.monotonic() > end:
                logs = "\n".join(f"--- {name}\n{self.log(name)[-2500:]}" for name in self.programs)
                raise AssertionError(f"timed out after {seconds} s: {what}\n{logs}")
            time.sleep(0.1)
        return value

    # --- The database -----------------------------------------------------------------------

    def sql(self, statement: str, **values: Any) -> list[Any]:
        with self.engine.begin() as connection:
            result = connection.execute(text(statement), values)
            return list(result) if result.returns_rows else []

    def number(self, statement: str, **values: Any) -> int:
        return int(self.sql(statement, **values)[0][0])

    def time_passes(self, *, hours: int = 0, minutes: int = 0) -> None:
        """Everything that is saved becomes older."""
        while True:
            try:
                self._make_older(hours * 60 + minutes)
                return
            except OperationalError as error:
                if not isinstance(error.orig, DeadlockDetected | LockNotAvailable):
                    raise
                time.sleep(0.1)

    def _make_older(self, minutes: int) -> None:
        with self.engine.begin() as connection:
            # It changes every row, and the programs go on meanwhile. When two wait for each other,
            # one of them must lose, and that must be this one and not a person. PostgreSQL looks
            # only once for each wait, after this time. If the other one comes later, it would look
            # after a second and lose. So this one never waits for so long.
            connection.execute(text("SET LOCAL deadlock_timeout = '1ms'"))
            connection.execute(text("SET LOCAL lock_timeout = '500ms'"))
            # Otherwise the entries of the audit could not be changed.
            connection.execute(text("SET LOCAL session_replication_role = replica"))
            tables: dict[str, list[str]] = defaultdict(list)
            for table, column in connection.execute(
                text(
                    "SELECT table_name, column_name FROM information_schema.columns"
                    " WHERE table_schema = 'public' AND data_type = 'timestamp with time zone'"
                )
            ):
                tables[table].append(f'"{column}" = "{column}" - make_interval(mins => :ago)')
            for table, changes in tables.items():
                connection.execute(
                    text(f'UPDATE "{table}" SET {", ".join(changes)}'),  # noqa: S608 - our tables
                    {"ago": minutes},
                )

    def move_in(self) -> None:
        """The demo people can sign in, and get emails from the post office of the test."""
        self.sql("UPDATE users SET email = replace(email, '@example.com', '@example.test')")
        self.sql("UPDATE users SET clerk_user_id = 'local_' || email")
        # So many complaints at the same time are no work for people.
        self.sql("UPDATE technician_profiles SET max_active_jobs = 500")
        addresses = [email for (email,) in self.sql("SELECT email FROM users")]
        self.more = {"EMAIL_ONLY_TO": json.dumps(addresses), **self.more}
        self.settings = self.settings.model_copy(update={"email_only_to": addresses})

    def open_work(self) -> dict[str, int]:
        """What still has to be done."""
        counts = {
            "events": "SELECT count(*) FROM outbox_events WHERE status = 'pending'",
            "events that nobody has handled": "SELECT count(*) FROM outbox_events o"
            " WHERE o.event_type = ANY(:types)"
            " AND NOT EXISTS (SELECT 1 FROM event_receipts r WHERE r.event_id = o.id)",
            "emails": "SELECT count(*) FROM notification_emails WHERE status = 'pending'",
            "workflows": "SELECT count(*) FROM workflow_runs"
            " WHERE execution_status NOT IN ('completed', 'cancelled')",
        }
        types = {"types": list(LIFECYCLE_EVENTS)}
        found = {
            name: self.number(statement, **(types if ":types" in statement else {}))
            for name, statement in counts.items()
        }
        return {name: number for name, number in found.items() if number}

    # --- What beat does ---------------------------------------------------------------------

    def regular_jobs(self) -> None:
        for job in REGULAR_JOBS:
            job.run(self.services)

    @property
    def services(self) -> Services:
        built = Services.build(
            self.settings,
            session_factory=self.factory,
            provider=FakeClerk(),
            email_sender=ResendClient(
                "made-up-key", sender="FieldOps <hello@fieldops.test>", transport=self._detour()
            ),
        )
        return replace(built, scanner=FakeScanner())

    def _detour(self) -> Detour:
        return Detour(self.post.url)

    @contextmanager
    def beat(self, every_s: float = 5) -> Iterator[None]:
        stop = threading.Event()

        def go_on() -> None:
            while not stop.wait(every_s):
                # Something is away now. The next time is soon.
                with contextlib.suppress(Exception):
                    self.regular_jobs()

        thread = threading.Thread(target=go_on, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(30)

    # --- Redis ------------------------------------------------------------------------------

    def redis_forgets(self) -> None:
        with redis.Redis(host="localhost", port=6379, db=REDIS_NUMBER) as client:
            client.flushdb()

    # --- The people -------------------------------------------------------------------------

    def person(self, email: str) -> "Person":
        return Person(self, email)


_LIMITS = ("REQUESTS_PER_MINUTE", "COMPLAINTS_PER_HOUR", "FILES_PER_HOUR", "MESSAGES_PER_HOUR")
_NOT_FROM_OUTSIDE = {"PROOF_FAULT", "PROOF_CHECKPOINT_URL", "HOUSE_FAULT"}


@dataclass
class Person:
    """Uses the API as the web app does: with a problem of the connection or the server, the same
    request is sent again, with the same key."""

    house: House
    email: str
    # Requests that were sent again.
    again: int = 0

    def __post_init__(self) -> None:
        now = int(time.time())
        token = sign(self.house.key, claims(f"local_{self.email}", exp=now + 7200))
        self.headers = {"Authorization": f"Bearer {token}"}

    def once(
        self,
        path: str,
        body: object = None,
        *,
        key: str | None = None,
        file: File | None = None,
        form: dict[str, str] | None = None,
    ) -> httpx2.Response:
        method = "GET" if key is None else "POST"
        return httpx2.request(
            method,
            f"{self.house.address}/api/v1{path}",
            headers=self.headers if key is None else {**self.headers, "Idempotency-Key": key},
            json=body,
            data=form,
            files=None if file is None else {"file": file},
            timeout=40,
        )

    def until_answered(
        self,
        path: str,
        body: object = None,
        *,
        file: File | None = None,
        form: dict[str, str] | None = None,
        key: str | None = None,
        seconds: float = 120,
    ) -> httpx2.Response:
        """A change when there is a body or a file. Returns when the server has no problem."""
        if key is None and (body is not None or file is not None):
            key = uuid4().hex
        end = time.monotonic() + seconds
        while True:
            try:
                answer = self.once(path, body, key=key, file=file, form=form)
                code = _code(answer)
                if answer.status_code < 500 and code != "OPERATION_IN_PROGRESS":
                    return answer
                if answer.status_code == 500:
                    # Whatever is away, the server knows it and says 503. This is a mistake of ours.
                    self.house.mistakes.append(f"{path}: {answer.text}")
                problem = f"{answer.status_code} {code}"
            except httpx2.TransportError as error:
                problem = type(error).__name__
            assert time.monotonic() < end, f"{path}: {problem} for {seconds} seconds"
            self.again += 1
            time.sleep(0.3)

    def get(self, path: str) -> Any:
        answer = self.until_answered(path)
        assert answer.status_code == 200, (path, answer.text)
        return answer.json()

    def send(
        self,
        path: str,
        body: object = None,
        *,
        file: File | None = None,
        form: dict[str, str] | None = None,
    ) -> Any:
        body = {} if body is None and file is None else body
        answer = self.until_answered(path, body, file=file, form=form)
        assert answer.status_code in (200, 201, 202), (path, answer.text)
        return answer.json()


def _code(answer: httpx2.Response) -> str:
    if answer.status_code < 400:
        return ""
    with contextlib.suppress(ValueError, KeyError, TypeError):
        return str(answer.json()["error"]["code"])
    return "?"


@contextmanager
def build_house(folder: Path, *, disk_mb: int | None = None, **more: str) -> Iterator[House]:
    """``more``: settings for all programs."""
    postgres = Postgres(size_mb=disk_mb)
    proxy = TcpProxy("localhost", 6379)
    post = PostOffice()
    key = SigningKey.new()
    try:
        with key_server(key) as keys:
            postgres.begin()
            settings = Settings(
                app_env=AppEnv.TEST,
                database_url=SecretStr(postgres.url),
                redis_url=SecretStr(f"redis://localhost:6379/{REDIS_NUMBER}"),
                storage_folder=folder / "storage",
                workflow_stall_seconds=10,
                _env_file=None,
            )
            command.upgrade(alembic_config(postgres.url), "head")
            setup_checkpointer(settings)
            engine = create_engine(
                postgres.url, poolclass=NullPool, connect_args={"connect_timeout": 2}
            )
            factory = sessionmaker(engine, expire_on_commit=False)
            seed_demo(factory)
            house = House(
                postgres=postgres,
                folder=folder,
                settings=settings,
                redis_proxy=proxy,
                post=post,
                key=key,
                keys=keys,
                engine=engine,
                factory=factory,
                more=more,
            )
            house.redis_forgets()
            house.move_in()
            try:
                yield house
            finally:
                for name in list(house.programs):
                    house.kill(name)
                house.redis_forgets()
    finally:
        proxy.close()
        post.close()
        postgres.end()
