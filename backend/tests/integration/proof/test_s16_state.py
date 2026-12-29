"""Scenario 16: a dispatcher, a worker and beat that stop are noticed, also without Redis, and
an outage of Redis or the database ends none of them (ADR 0016).

They are the real programs, as the README starts them. The state is about a whole server, so this
test has a database of its own, and a number of its own on the Redis server. Nobody waits for
minutes here: the signs are made older, and who is alive soon gives a new one.
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import redis
from alembic import command
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.application.background_state import AlertCode, Facts, alerts
from app.config import AppEnv, Settings
from app.infrastructure.background_state import look
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.workers.celery_app import build_celery
from app.workers.jobs import Queue, sign_task
from app.workers.watched import expected_work
from tests.integration.databases import BACKEND_DIR, alembic_config, temporary_database
from tests.integration.proof.conftest import REDIS_URL, START_SECONDS, WINDOWS
from tests.integration.proof.proxy import TcpProxy

pytestmark = pytest.mark.proof
# Not the one of the other scenarios: these programs use the normal names of the queues.
OWN_REDIS = REDIS_URL.rsplit("/", 1)[0] + "/13"
QUEUES = ",".join(queue.value for queue in Queue)
C = AlertCode


def _free_port() -> int:
    with socket.socket() as one:
        one.bind(("127.0.0.1", 0))
        port: int = one.getsockname()[1]
        return port


@dataclass
class Server:
    settings: Settings
    factory: sessionmaker[Session]
    folder: Path
    redis_proxy: TcpProxy
    database_proxy: TcpProxy
    programs: dict[str, subprocess.Popen[bytes]] = field(default_factory=dict)

    def start(self, name: str, *arguments: str, ready: str) -> None:
        url = make_url(self.settings.database_url.get_secret_value()).set(
            host="127.0.0.1", port=self.database_proxy.port
        )
        env = {
            **os.environ,
            "PYTHONPATH": str(BACKEND_DIR),
            "PYTHONUNBUFFERED": "1",
            "APP_ENV": "test",
            "LOG_LEVEL": "INFO",
            "DATABASE_URL": url.render_as_string(hide_password=False),
            "REDIS_URL": self.redis_url,
            "STORAGE_FOLDER": str(self.folder / "storage"),
        }
        with (self.folder / f"{name}.log").open("wb") as log:
            # In a folder without an .env file.
            self.programs[name] = subprocess.Popen(  # noqa: S603 - our own programs
                [sys.executable, "-m", *arguments],
                cwd=self.folder,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=not WINDOWS,
            )
        self.wait(lambda: ready in self.log(name), f"{name} started", START_SECONDS)

    @property
    def redis_url(self) -> str:
        return f"redis://127.0.0.1:{self.redis_proxy.port}/13"

    def log(self, name: str) -> str:
        return (self.folder / f"{name}.log").read_text(errors="replace")

    def lines(self, name: str) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log(name).splitlines() if line.startswith("{")]

    def stop(self, name: str) -> None:
        program = self.programs.pop(name)
        if program.poll() is not None:
            return  # It has ended by itself, and the test says so.
        if sys.platform == "win32":
            program.kill()
        else:
            os.killpg(program.pid, signal.SIGKILL)
        program.wait(20)

    def wait(self, check: Any, what: str, seconds: float = 90) -> None:
        end = time.monotonic() + seconds
        while not check():
            for name, program in self.programs.items():
                assert program.poll() is None, f"{name} has ended\n{self.log(name)[-3000:]}"
            logs = "\n".join(self.log(name)[-1500:] for name in self.programs)
            assert time.monotonic() < end, f"{what}\n{self.look()}\n{logs}"
            time.sleep(0.2)

    def look(self) -> Facts:
        settings = self.settings.model_copy(update={"redis_url": SecretStr(self.redis_url)})
        # The disk of the computer that runs the tests is nobody's problem here.
        return replace(look(settings, expected_work()), disks={})

    def alerts(self) -> set[tuple[AlertCode, str]]:
        return {(one.code, one.about) for one in alerts(self.look())}

    def time_passes(self) -> None:
        """40 minutes. Only of the signs: nobody has to wait."""
        with self.factory.begin() as session:
            session.execute(
                text(
                    "UPDATE background_signs SET seen_at = seen_at - interval '40 minutes'"
                    " WHERE name NOT LIKE 'job:%'"
                )
            )

    def ask_the_workers(self) -> None:
        """As beat does it every minute."""
        app = build_celery(
            self.settings.model_copy(update={"redis_url": SecretStr(self.redis_url)})
        )
        for queue in Queue:
            app.send_task(sign_task(queue), queue=queue.value, expires=50)
        app.close()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    with temporary_database() as url, redis.Redis.from_url(OWN_REDIS) as client:
        command.upgrade(alembic_config(url), "head")
        settings = Settings(app_env=AppEnv.TEST, database_url=SecretStr(url), _env_file=None)
        setup_checkpointer(settings)
        engine = build_engine(settings)
        for_redis, for_database = urlsplit(OWN_REDIS), make_url(url)
        redis_proxy = TcpProxy(for_redis.hostname or "localhost", for_redis.port or 6379)
        database_proxy = TcpProxy(for_database.host or "localhost", for_database.port or 5432)
        server = Server(
            settings, build_session_factory(engine), tmp_path, redis_proxy, database_proxy
        )
        before = set(client.scan_iter())
        try:
            server.start(
                "dispatcher", "app.commands", "dispatch-outbox", "--watch", ready="started"
            )
            server.start(
                "worker", "celery", "-A", "app.workers.celery_app", "worker",
                "-P", "threads", "-c", "2", "-Q", QUEUES, ready=" ready.",
            )  # fmt: skip
            server.start("beat", "celery", "-A", "app.workers.celery_app", "beat", ready="Starting")
            server.start(
                "api",
                "uvicorn",
                "app.main:app",
                "--port",
                str(_free_port()),
                ready="startup complete",
            )
            server.ask_the_workers()
            server.wait(lambda: server.alerts() == set(), "everybody is alive")
            yield server
        finally:
            for name in list(server.programs):
                server.stop(name)
            redis_proxy.close()
            database_proxy.close()
            engine.dispose()
            for name in set(client.scan_iter()) - before:
                client.delete(name)


def test_each_program_that_stops_is_noticed(server: Server) -> None:
    server.stop("worker")
    server.time_passes()
    without_worker = {(C.QUEUE_WITHOUT_WORKER, queue.value) for queue in Queue}
    # The dispatcher and beat give a new sign, and the worker cannot.
    server.wait(lambda: server.alerts() == without_worker, "the worker is missed")

    server.stop("beat")
    server.time_passes()
    server.wait(lambda: server.alerts() == {(C.BEAT_SILENT, "")}, "beat is missed")

    server.stop("dispatcher")
    server.time_passes()
    assert server.alerts() == {(C.BEAT_SILENT, ""), (C.DISPATCHER_SILENT, "")}

    server.stop("api")
    with server.factory.begin() as session:
        session.execute(text("UPDATE api_minutes SET seen_at = seen_at - interval '40 minutes'"))
    assert server.alerts() == {
        *((C.BEAT_SILENT, ""), (C.DISPATCHER_SILENT, "")),
        (C.API_SILENT, ""),
    }


def test_without_redis_a_dispatcher_that_stops_is_noticed_too(server: Server) -> None:
    server.redis_proxy.cut()
    server.time_passes()
    # Workers and beat cannot do anything now, and nobody says that they are dead.
    server.wait(lambda: server.alerts() == {(C.REDIS_AWAY, "")}, "only Redis is away")
    server.stop("dispatcher")
    server.time_passes()
    assert server.alerts() == {(C.REDIS_AWAY, ""), (C.DISPATCHER_SILENT, "")}


def test_nobody_ends_when_redis_or_the_database_is_away(server: Server) -> None:
    sizes = {name: len(server.log(name)) for name in server.programs}
    server.redis_proxy.cut()
    server.database_proxy.cut()
    time.sleep(12)
    server.redis_proxy.restore()
    server.database_proxy.restore()

    # ``wait`` also sees when a program has ended.
    server.time_passes()

    def works_again() -> bool:
        server.ask_the_workers()
        time.sleep(1)
        return server.alerts() == set()

    server.wait(works_again, "everybody is back")
    for name, before in sizes.items():
        new = [line for line in server.log(name)[before:].splitlines() if line]
        # One problem is a few lines, and all of them are lines of the log.
        assert len(new) <= 25, "\n".join(new)
        assert all(line.startswith("{") for line in new), "\n".join(new)
    away = [line["message"] for line in server.lines("dispatcher")]
    assert away.count("the dispatcher cannot reach the database") == 1
    assert away.count("the dispatcher works again") == 1
