"""A whole server in one process, for tests of backups (ADR 0016): the API, the dispatcher and the
workers, on one database, one folder and a Redis of its own.

``Server.away`` takes everything from it, and ``Server.restored`` is a new one, which has nothing
but the backup. The people, Clerk and the post are outside, so they remember.
"""

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi import FastAPI
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import Engine, delete, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.api.auth import build_auth
from app.application.knowledge.search import KnowledgeSearch
from app.config import AppEnv, Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import OutboxEvent
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.infrastructure.scanners import FakeScanner
from app.main import create_app
from app.workers.jobs import REGULAR_JOBS, Services, direct_handlers
from app.workers.workflow import WorkflowRuntime, direct_workflow_handlers
from tests.clerk import build_verifier, key_server
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.signin import KEY, FakeClerk
from tests.integration.test_background_state import DONE
from tests.integration.test_emails import FakePost, Mail
from tests.integration.test_files import Files
from tests.integration.test_intake import Http, make_intake
from tests.integration.test_knowledge import Inspector, Knowledge
from tests.integration.world import World, build_world

# Nobody else uses this number. 13 and 14 are for the proof.
REDIS_NUMBER = 12
# Two groups of tests can run at the same time. Whoever has the lock here has number 12.
_LOCKS_NUMBER = 11


@cache
def pg_container() -> str:
    """The container of the PostgreSQL that the tests use. pg_dump must have its version, so it runs
    in a second one of the same image."""
    if given := os.environ.get("PG_TOOLS_CONTAINER"):
        return given
    port = make_url(Settings().database_url.get_secret_value()).port or 5432
    try:
        found = subprocess.run(  # noqa: S603 - only a number of our own
            ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        found = []
    if not found:
        # Never in silence: without these tests nobody knows whether a backup works.
        pytest.fail("Tests of backups need PostgreSQL in a container of this computer.")
    return found[0]


def redis_url(number: int = REDIS_NUMBER) -> str:
    return (
        make_url(Settings().redis_url.get_secret_value())
        .set(database=str(number))
        .render_as_string(hide_password=False)
    )


@dataclass
class Server:
    settings: Settings
    world: World
    clerk: FakeClerk
    post: FakePost
    app: FastAPI
    engine: Engine
    factory: sessionmaker[Session]
    runtime: WorkflowRuntime
    services: Services
    knowledge: Knowledge
    mail: Mail = field(init=False)
    files: Files = field(init=False)
    http: Http = field(init=False)

    def __post_init__(self) -> None:
        self.mail = Mail(make_intake(self.factory, self.world), self.services, self.post)
        self.mail.allow(everybody=True)
        self.files = Files(self.app, self.mail)
        self.http = Http(self.app, self.world)

    @property
    def handlers(self) -> dict[str, Any]:
        services = replace(self.services, allowed_addresses=self.mail.services.allowed_addresses)
        return {**direct_workflow_handlers(self.runtime), **direct_handlers(services)}

    def work(self) -> None:
        """The dispatcher and all workers, until nothing is due."""
        dispatcher = OutboxDispatcher(self.factory, self.handlers)
        for _ in range(20):
            counts = dispatcher.run_once()
            if not (counts.dispatched or counts.to_retry):
                return

    @contextmanager
    def working(self) -> Iterator[None]:
        """All the time, next to something else."""
        stop = threading.Event()

        def go_on() -> None:
            while not stop.wait(0.2):
                self.work()

        thread = threading.Thread(target=go_on)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def regular_jobs(self) -> None:
        for job in REGULAR_JOBS:
            job.run(self.services)
        self.work()

    def sql(self, statement: str, **values: Any) -> list[Any]:
        with self.engine.begin() as connection:
            result = connection.execute(text(statement), values)
            return list(result) if result.returns_rows else []


@contextmanager
def _running(
    settings: Settings, clerk: FakeClerk, post: FakePost, world: World
) -> Iterator[Server]:
    engine = build_engine(settings)
    factory = build_session_factory(engine)
    app = create_app(settings)
    runtime = WorkflowRuntime.build(settings, factory)
    services = replace(
        Services.build(settings, session_factory=factory, provider=clerk, email_sender=post),
        scanner=FakeScanner(),
    )
    inspector = Inspector()
    inspector.cleans = True
    try:
        with key_server(KEY) as server:
            app.state.auth = build_auth(build_verifier(server), clerk, app.state.session_factory)
            knowledge = Knowledge(Http(app, world), factory, services, inspector)
            app.state.knowledge = KnowledgeSearch(unit_of_work_factory(factory), knowledge.embedder)
            knowledge.services = services = replace(
                services,
                inspector=inspector,
                reader=knowledge.reader,
                embedder=knowledge.embedder,
            )
            yield Server(
                settings, world, clerk, post, app, engine, factory, runtime, services, knowledge
            )
    finally:
        # A restore wants to be alone with its database.
        runtime.checkpoints.close()
        services.housekeeping.saver.__self__.close()  # type: ignore[attr-defined]
        app.state.engine.dispose()
        engine.dispose()


def server_settings(url: str, folder: Path) -> Settings:
    """``folder`` holds the backups and their key. The files of the app are in one of their own, so
    that they can be lost."""
    return Settings(
        app_env=AppEnv.TEST,
        database_url=SecretStr(url),
        redis_url=SecretStr(redis_url()),
        storage_folder=folder / f"storage-{make_url(url).database}",
        backup_folder=folder / "backups",
        backup_key_file=folder / "backup.key",
        pg_tools_container=pg_container(),
        _env_file=None,
    )


@contextmanager
def new_server(folder: Path) -> Iterator[Server]:
    """With a row in every table. What the world has left open is done."""
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        settings = server_settings(url, folder)
        setup_checkpointer(settings)
        engine = build_engine(settings)
        factory = build_session_factory(engine)
        world = build_world(factory)
        with factory.begin() as session:
            session.execute(delete(OutboxEvent))
            for record, values in DONE.items():
                session.execute(update(record).values(**values))
        engine.dispose()
        # Its rows name files that nobody has ever written.
        with _running(settings, FakeClerk(), FakePost(), world) as server:
            server.sql("UPDATE import_jobs SET purged_at = now()")
            server.sql("UPDATE evidence_items SET status = 'refused', refusal = 'file_missing'")
            server.sql("UPDATE knowledge_doc_versions SET file_deleted_at = now()")
            yield server


def everything_is_lost(server: Server) -> None:
    server.runtime.checkpoints.close()
    server.app.state.engine.dispose()
    server.engine.dispose()
    server.sql("DROP SCHEMA public CASCADE")
    server.sql("DROP SCHEMA langgraph CASCADE")
    server.engine.dispose()
    shutil.rmtree(server.settings.storage_folder, ignore_errors=True)


@contextmanager
def another_server(
    old: Server, settings: Settings, post: FakePost | None = None
) -> Iterator[Server]:
    """The same app, people and post, with the database and the files of ``settings``."""
    with _running(settings, old.clerk, post or old.post, old.world) as server:
        yield server


@contextmanager
def empty_place(old: Server) -> Iterator[Settings]:
    """A new, empty database, and a folder that is not there yet."""
    folder = old.settings.storage_folder.parent
    with temporary_database() as url:
        yield server_settings(url, folder)


@contextmanager
def own_redis() -> Iterator["Redis"]:
    with (
        Redis.from_url(redis_url(_LOCKS_NUMBER)) as locks,
        locks.lock("tests of backups", timeout=300, blocking_timeout=300),
        Redis.from_url(redis_url()) as client,
    ):
        client.flushdb()
        yield client
        client.flushdb()


def details(backup: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((backup / "backup.json").read_text(encoding="utf-8"))
    return found
