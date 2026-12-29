"""Changing the database of a server (ADR 0016): ``python -m app.commands migrate``."""

import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app.commands.__main__ import run
from app.config import BACKEND, AppEnv, Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database import migrations
from tests.integration.databases import alembic_config, temporary_database

pytestmark = pytest.mark.integration
# From the names of the files, and not from the code that is tested here.
NEWEST = max(path.name[:4] for path in (BACKEND / "migrations" / "versions").glob("[0-9]*.py"))


@pytest.fixture
def settings(tmp_path: Path) -> Iterator[Settings]:
    """A server that must have backups, with an empty database."""
    with temporary_database() as url:
        yield Settings(
            app_env=AppEnv.TEST,
            database_url=SecretStr(url),
            backup_folder=tmp_path,
            _env_file=None,
        )


def _plain(settings: Settings) -> str:
    url = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


def _sql(settings: Settings, statement: str) -> list[tuple[object, ...]]:
    with psycopg.connect(_plain(settings), autocommit=True) as connection:
        done = connection.execute(statement)
        return list(done.fetchall()) if done.description else []


def _version(settings: Settings) -> str | None:
    return migrations.current_revision(settings)


def _to(settings: Settings, revision: str) -> None:
    command.upgrade(alembic_config(settings.database_url.get_secret_value()), revision)


def test_a_new_server_needs_no_backup(settings: Settings) -> None:
    assert run(["migrate"], settings=settings) == 0
    assert _version(settings) == NEWEST
    assert _sql(settings, "SELECT count(*) FROM langgraph.checkpoints") == [(0,)]
    # And doing it again changes nothing, and needs none either.
    assert run(["migrate"], settings=settings) == 0


def _somebody_works(settings: Settings) -> None:
    _sql(
        settings,
        "INSERT INTO organizations (id, name, status) VALUES (gen_random_uuid(), 'Acme', 'active')",
    )


@pytest.mark.parametrize("revision", ["0001", "0029", "0043"])
def test_a_first_installation_that_broke_off_goes_on(settings: Settings, revision: str) -> None:
    """Before, it ended with an error: the table with the last backup was not there yet. And a
    backup of a half database is not possible."""
    _to(settings, revision)
    assert run(["migrate"], settings=settings) == 0
    assert _version(settings) == NEWEST


def test_without_a_fresh_backup_nothing_changes(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    _to(settings, "0036")
    _somebody_works(settings)
    # At this version there is no table that knows of a backup.
    assert run(["migrate"], settings=settings) == 1
    _to(settings, "0037")
    assert run(["migrate"], settings=settings) == 1
    assert "backup --before-release" in capsys.readouterr().err
    sign = "INSERT INTO background_signs (name, seen_at) VALUES ('backup', now() - interval '{}')"
    _sql(settings, sign.format("61 minutes"))
    assert run(["migrate"], settings=settings) == 1
    assert _version(settings) == "0037"

    _sql(settings, "DELETE FROM background_signs")
    _sql(settings, sign.format("59 minutes"))
    assert run(["migrate"], settings=settings) == 0
    assert _version(settings) == NEWEST


def test_a_migration_that_fails_in_the_middle_leaves_a_whole_database(
    settings: Settings, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """0036 is done, and 0037 fails at its first step. Then its cause is gone."""
    _to(settings, "0035")
    without = settings.model_copy(update={"backup_folder": None})
    _sql(settings, "CREATE TABLE background_signs (x int)")

    assert run(["migrate"], settings=without) == 1
    said = capsys.readouterr().err
    assert "complete at the version 0036" in said and "Never go back" in said
    assert _version(settings) == "0036"
    # Nothing of 0037 is there, and all of 0036.
    assert _sql(
        settings,
        "SELECT count(*) FROM information_schema.columns"
        " WHERE table_name = 'outbox_events' AND column_name = 'due_at'",
    ) == [(0,)]
    assert _sql(settings, "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal") == [(2,)]

    _sql(settings, "DROP TABLE background_signs")
    assert run(["migrate"], settings=without) == 0
    assert _version(settings) == NEWEST


def test_an_index_that_broke_off_is_built_again(settings: Settings) -> None:
    """0039 builds it while people work, so it is no transaction. A long read holds it up, and then
    the connection is gone."""
    _to(settings, "0038")
    with psycopg.connect(_plain(settings)) as reader:
        reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        reader.execute("SELECT count(*) FROM outbox_events")
        failed: list[Exception] = []

        def migrate() -> None:
            try:
                _to(settings, "head")
            except Exception as error:
                failed.append(error)

        thread = threading.Thread(target=migrate)
        thread.start()
        building = "SELECT pid FROM pg_stat_activity WHERE query LIKE 'CREATE INDEX CONCURRENTLY%'"
        building += " AND datname = current_database() AND wait_event_type = 'Lock'"
        for _ in range(100):
            if found := _sql(settings, building):
                break
            time.sleep(0.05)
        _sql(settings, f"SELECT pg_terminate_backend({found[0][0]})")
        thread.join()
    assert failed
    assert _version(settings) == "0038"
    broken = "SELECT indexrelid::regclass::text FROM pg_index WHERE NOT indisvalid"
    assert _sql(settings, broken) == [("ix_outbox_events_dispatched",)]

    without = settings.model_copy(update={"backup_folder": None})
    assert run(["migrate"], settings=without) == 0
    assert _sql(settings, broken) == []
    assert _version(settings) == NEWEST


def test_the_checkpoint_tables_are_repaired(settings: Settings) -> None:
    """The saver sees that an index with this name is there, and says that all is well."""
    _to(settings, "head")
    setup_checkpointer(settings)
    indexes = (
        "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid"
        " WHERE c.relnamespace = 'langgraph'::regnamespace AND indisvalid ORDER BY 1"
    )
    before = _sql(settings, indexes)
    assert ("checkpoints_thread_id_idx",) in before
    # As if it had broken off, and as it is after a restore of such a database.
    _sql(
        settings,
        "UPDATE pg_index SET indisvalid = false"
        " WHERE indexrelid = 'langgraph.checkpoints_thread_id_idx'::regclass",
    )
    _sql(settings, "DROP INDEX langgraph.checkpoint_writes_thread_id_idx")
    assert len(_sql(settings, indexes)) == len(before) - 2

    setup_checkpointer(settings)

    assert _sql(settings, indexes) == before


# --- Locks ----------------------------------------------------------------------------------


def test_a_migration_gives_up_before_everybody_waits(settings: Settings) -> None:
    """0037 needs a heavy lock on the events. Somebody reads them for a long time. Before, the
    migration waited without end, and everybody else waited behind it."""
    _to(settings, "0036")
    with psycopg.connect(_plain(settings)) as reader:
        reader.execute("SELECT count(*) FROM outbox_events")
        started = time.monotonic()
        with pytest.raises(OperationalError, match="lock timeout"):
            _to(settings, "head")
        assert 4.5 < time.monotonic() - started < 9
        # Nobody waits any more.
        with psycopg.connect(_plain(settings), options="-c statement_timeout=2000") as person:
            person.execute("SELECT count(*) FROM outbox_events")
    assert _version(settings) == "0036"

    # The command tries again, and then the reader is gone.
    waited: list[float] = []
    with psycopg.connect(_plain(settings)) as reader:
        reader.execute("SELECT count(*) FROM outbox_events")

        def wait(seconds: float) -> None:
            waited.append(seconds)
            reader.rollback()

        migrations.upgrade(settings, wait=wait)
    assert waited == [migrations.WAIT_S]
    assert _version(settings) == NEWEST


def test_the_command_says_that_a_table_is_busy(
    settings: Settings, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(*_: object) -> None:
        raise migrations.TableIsBusyError

    monkeypatch.setattr("app.commands.migrate.upgrade", busy)
    assert run(["migrate"], settings=settings) == 1
    assert "uses a table for a long time" in capsys.readouterr().err


# --- On a server only through the command ---------------------------------------------------


def test_alembic_itself_does_nothing_on_a_server(settings: Settings) -> None:
    """Neither forward without a backup, nor back, which deletes data."""
    _to(settings, "head")
    for step in (["upgrade", "head"], ["downgrade", "-1"]):
        done = subprocess.run(  # noqa: S603 - our own program
            [sys.executable, "-m", "alembic", *step],
            cwd=BACKEND,
            env={
                "PATH": "",
                "APP_ENV": "staging",
                # Nobody listens there. It ends before it asks.
                "DATABASE_URL": "postgresql+psycopg://app:a-made-up-password@localhost:1/fieldops",
                "REDIS_URL": "redis://:a-made-up-password@localhost:1/0",
                "STORAGE_FOLDER": "/srv/fieldops",
                "CLERK_ISSUER": "https://clerk.example.test",
                "CLERK_JWKS_URL": "https://clerk.example.test/keys",
                "CLERK_SECRET_KEY": "made-up",
                "FRONTEND_URL": "https://app.example.test",
                "CLERK_AUTHORIZED_PARTIES": '["https://app.example.test"]',
                "CORS_ALLOWED_ORIGINS": '["https://app.example.test"]',
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode != 0
        assert "python -m app.commands migrate" in done.stderr
    assert _version(settings) == NEWEST
