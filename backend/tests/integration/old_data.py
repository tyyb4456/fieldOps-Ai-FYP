"""A database of its own for tests that delete: the deletion looks at all organizations, and the
shared database has the rows of all other tests.

``made`` has a row in every table, about one complaint that has ended. Each test gets a copy.
"""

# ruff: noqa: S608 - only names of our own tables

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from alembic import command
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

import app.infrastructure.database.models  # noqa: F401 - registers the tables
from app.application.evidence.upload import preview_key
from app.config import Settings
from app.domain.retention.rules import Kind
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.base import Base
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.retention.by_age import DeletionByAge
from app.infrastructure.storage.local import LocalFileStorage
from app.workers.workflow import LIFECYCLE_EVENTS
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.world import World, build_world

# What the deletion writes down about itself.
OWN = frozenset({"retention_switch", "retention_days"})
TABLES = sorted(Base.metadata.tables)

# The world is still at work on its complaint. Afterwards nobody needs anything of it any more.
_ENDED = """
UPDATE organizations SET created_at = now() - interval '20 years';
UPDATE complaints SET status = 'completed', completed_at = now(), closed_by = 'customer',
    status_changed_at = now(), description = 'It drips.', symptoms = '{"code": "E7"}';
UPDATE workflow_runs SET execution_status = 'completed', graph_version = 'x', finished_at = now();
UPDATE agent_runs SET status = 'completed', finished_at = now();
UPDATE outbox_events SET status = 'dispatched', dispatched_at = now();
UPDATE event_receipts SET event_id = (SELECT id FROM outbox_events LIMIT 1);
UPDATE task_failures SET status = 'resolved', resolved_at = now();
UPDATE evidence_items SET status = 'available', used_for = 'complaint', used_by_id = complaint_id,
    storage_key = 'evidence/' || organization_id || '/' || id || '.jpg';
UPDATE import_jobs SET purged_at = now();
UPDATE knowledge_doc_versions SET file_deleted_at = now();
"""


def run_sql(engine: Engine, statement: str, **values: Any) -> list[Any]:
    """Also of audit entries, which nobody can change otherwise."""
    with engine.begin() as connection:
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        result = connection.execute(text(statement), values)
        return list(result) if result.returns_rows else []


@dataclass
class OldData:
    url: str
    engine: Engine
    factory: sessionmaker[Session]
    world: World
    folder: Path
    storage: LocalFileStorage = field(init=False)
    by_age: DeletionByAge = field(init=False)

    def __post_init__(self) -> None:
        self.storage = LocalFileStorage(self.folder)
        self.by_age = DeletionByAge(
            session_factory=self.factory,
            storage=self.storage,
            storage_folder=self.folder,
            content_months=24,
            workflow_events=LIFECYCLE_EVENTS,
        )
        for (key,) in self.sql("SELECT storage_key FROM evidence_items"):
            self.save(key)
            self.save(preview_key(key))

    @property
    def settings(self) -> Settings:
        return Settings(
            database_url=SecretStr(self.url), storage_folder=self.folder, _env_file=None
        )

    def sql(self, statement: str, **values: Any) -> list[Any]:
        return run_sql(self.engine, statement, **values)

    def one(self, statement: str, **values: Any) -> Any:
        ((value,),) = self.sql(statement, **values)
        return value

    def save(self, key: str, *, days_old: float = 0) -> Path:
        self.storage.save(key, b"content")
        path = self.folder / key
        at = time.time() - days_old * 24 * 3600
        os.utime(path, (at, at))
        return path

    def files(self) -> set[str]:
        return {
            path.relative_to(self.folder).as_posix()
            for path in self.folder.rglob("*")
            if path.is_file()
        }

    def on(self) -> None:
        self.by_age.switch_on(total=self.by_age.show().total)

    def everything(self) -> dict[str, list[str]]:
        """Every row of every table, as text."""
        return {
            table: sorted(row for (row,) in self.sql(f'SELECT t::text FROM "{table}" t'))
            for table in TABLES
        }

    def changed_by(self, before: dict[str, list[str]]) -> set[str]:
        after = self.everything()
        return {table for table in TABLES if before[table] != after[table]} - OWN

    def due(self) -> dict[Kind, int]:
        return {kind: n for kind, n in self.by_age.show().due.items() if n}


@contextmanager
def made() -> Iterator[tuple[str, World]]:
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        setup_checkpointer(Settings(database_url=SecretStr(url), _env_file=None))
        engine = create_engine(url)
        world = build_world(build_session_factory(engine))
        for statement in _ENDED.split(";\n"):
            if statement.strip():
                run_sql(engine, statement.replace(":", r"\:"))
        engine.dispose()
        yield url, world


@contextmanager
def copy_of(made_one: tuple[str, World], folder: Path) -> Iterator[OldData]:
    url, world = made_one
    with temporary_database(copy_of=url) as copy:
        engine = build_engine(Settings(database_url=SecretStr(copy), _env_file=None))
        try:
            yield OldData(copy, engine, build_session_factory(engine), world, folder)
        finally:
            engine.dispose()
