"""Making a backup, checking it, and what goes wrong (ADR 0016). Each test has a folder of its own,
and all have the same database, with a row in every table."""

import errno
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from sqlalchemy import Engine, delete, text
from sqlalchemy.orm import Session, sessionmaker

import app.infrastructure.backup.folder as folder_module
import app.infrastructure.backup.make as make_module
from app.application.background_state import AlertCode, Level, alerts
from app.commands.__main__ import run
from app.commands.backup import BackupProgram
from app.config import Settings
from app.domain.backups import BackupError, BackupKind, BackupProblem
from app.domain.retention.requests import ErasureKind
from app.infrastructure.background_state import look
from app.infrastructure.backup.check import CannotTryError, count_rows, read_everything
from app.infrastructure.backup.folder import BackupFolder, Contents
from app.infrastructure.backup.make import BackupMaker
from app.infrastructure.backup.postgres import Address, PostgresTools
from app.infrastructure.backup.sealed import Keys, new_key_file
from app.infrastructure.backup.written_down import ErasureRequest, WrittenDown
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import BackgroundSign
from app.infrastructure.database.one_at_a_time import TAKE, SomebodyElseError
from app.infrastructure.execution.signs import (
    BACKUP,
    BACKUP_FAILED,
    BACKUP_TRIED,
    LOST_FILES,
    seen,
)
from app.workers.watched import expected_work
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.servers import details, pg_container, server_settings
from tests.integration.world import World, build_world

pytestmark = pytest.mark.integration
P = BackupProblem
MAKE = "app.infrastructure.backup.make"
HOUR = timedelta(hours=1)
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


@dataclass
class Source:
    """The database that is saved."""

    url: str
    engine: Engine
    factory: sessionmaker[Session]
    world: World


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Source]:
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        settings = server_settings(url, tmp_path_factory.mktemp("source"))
        setup_checkpointer(settings)
        engine = build_engine(settings)
        factory = build_session_factory(engine)
        world = build_world(factory)
        with engine.begin() as connection:
            connection.execute(text("UPDATE import_jobs SET purged_at = now()"))
            connection.execute(text("UPDATE knowledge_doc_versions SET file_deleted_at = now()"))
            connection.execute(text("DELETE FROM evidence_items"))
        yield Source(url, engine, factory, world)
        engine.dispose()


@dataclass
class Place:
    source: Source
    settings: Settings

    @property
    def folder(self) -> BackupFolder:
        assert self.settings.backup_folder is not None
        assert self.settings.backup_key_file is not None
        return BackupFolder(self.settings.backup_folder, Keys.read(self.settings.backup_key_file))

    @property
    def tools(self) -> PostgresTools:
        return PostgresTools(pg_container())

    @property
    def maker(self) -> BackupMaker:
        return BackupMaker(
            at=Address.of(self.settings),
            folder=self.folder,
            storage=self.settings.storage_folder,
            tools=self.tools,
            keep_days=30,
        )

    def make(self, *, tried: bool = True, **options: Any) -> make_module.MadeBackup:
        """``tried``: one was restored a moment ago, so this one is only read."""
        options = {
            "last_tried": options.get("now", datetime.now(UTC)) if tried else None,
            **options,
        }
        return self.maker.make(options.pop("kind", BackupKind.REGULAR), **options)

    def ids(self) -> list[str]:
        """The newest first."""
        return [one.id for one in self.folder.backups()]

    def signs(self) -> dict[str, tuple[datetime, int | None]]:
        with self.source.factory() as session:
            return seen(session)

    def is_clean(self) -> bool:
        """Nothing half is left."""
        return not [one for one in self.folder.path.rglob("*") if ".part" in one.name]

    def add_file(self, content: bytes = b"a photo", status: str = "available") -> str:
        """With its row. Returns its key."""
        file_id, world = uuid4(), self.source.world
        key = f"evidence/{world.organization_id}/{file_id}.pdf"
        path = self.settings.storage_folder / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        with self.source.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO evidence_items (id, organization_id, complaint_id, status,"
                    " submitted_by_user_id, evidence_type, storage_key, content_type, size_bytes,"
                    " checksum_sha256, original_file_name, submitted_role)"
                    " SELECT :id, organization_id, id, :status, :person, 'document', :key,"
                    " 'application/pdf', :size, :sha256, 'a.pdf', 'customer'"
                    " FROM complaints WHERE organization_id = :organization LIMIT 1"
                ),
                {
                    "id": file_id,
                    "status": status,
                    "person": world.customer_id,
                    "key": key,
                    "size": len(content),
                    "sha256": sha256(content).hexdigest(),
                    "organization": world.organization_id,
                },
            )
        return key


@pytest.fixture
def place(source: Source, tmp_path: Path) -> Iterator[Place]:
    settings = server_settings(source.url, tmp_path)
    assert settings.backup_key_file is not None
    new_key_file(settings.backup_key_file)
    yield Place(source, settings)
    with source.engine.begin() as connection:
        connection.execute(text("DELETE FROM evidence_items"))
        connection.execute(delete(BackgroundSign))


# --- What is in it --------------------------------------------------------------------------


def test_a_backup_has_everything_and_was_restored_once(place: Place) -> None:
    key = place.add_file(b"content")
    made = place.make(tried=False, kind=BackupKind.RELEASE)

    contents = place.folder.contents(made.backup.id)
    with place.source.engine.connect() as connection:
        for table in ("public.audit_events", "public.messages", "langgraph.checkpoints"):
            count = connection.scalar(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
            assert contents.rows[table] == count
    assert "public.alembic_version" in contents.rows
    assert set(contents.extensions) == {"plpgsql", "vector"}
    assert set(contents.files) == {key}
    assert (made.was_restored, made.copied_files, made.files.lost) == (True, 1, 0)
    shown = details(made.backup.path)
    assert shown["was_restored"] is True and shown["kind"] == "release"
    # Everybody may read this file, so it names nothing of the app.
    assert (
        str(place.source.world.organization_id)
        not in (made.backup.path / "backup.json").read_text()
    )
    # The database of the test is gone again.
    with place.source.engine.connect() as connection:
        assert not connection.scalar(
            text("SELECT count(*) FROM pg_database WHERE datname LIKE current_database() || '_%'")
        )
    assert place.is_clean()


def test_nothing_in_the_folder_can_be_read_without_the_key(place: Place) -> None:
    place.add_file(b"the text of a file, which nobody may see")
    place.make()
    names = [one.name for one in place.folder.path.rglob("*")]

    assert not any("evidence" in name for name in names)
    for path in place.folder.path.rglob("*.sealed"):
        content = path.read_bytes()
        assert b"the text of a file" not in content and b"evidence/" not in content
        # How a backup of pg_dump begins.
        assert b"PGDMP" not in content


def test_a_file_is_copied_once_and_only_when_it_is_new(place: Place) -> None:
    first = place.add_file(b"first")
    assert place.make().copied_files == 1
    second = place.add_file(b"second")
    made = place.make()

    assert made.copied_files == 1
    assert set(place.folder.contents(made.backup.id).files) == {first, second}
    assert len(list((place.folder.path / "files").rglob("*.sealed"))) == 2


def test_a_row_that_comes_later_is_not_in_it(place: Place) -> None:
    """The lists and pg_dump see the same moment, also while people go on working."""
    tools, late = place.tools, []

    class Slow(PostgresTools):
        def output(self, *arguments: str, **options: Any) -> Iterator[bytes]:  # type: ignore[override]
            if "--version" not in arguments:
                late.append(place.add_file(b"later"))
            return tools.output(*arguments, **options)  # type: ignore[arg-type]

    # If the dump had this row, the test of the restore would find one row too many.
    made = replace(place.maker, tools=Slow(pg_container())).make(
        BackupKind.RELEASE, last_tried=None
    )

    assert late and made.was_restored
    assert late[0] not in place.folder.contents(made.backup.id).files


# --- What goes wrong while it is made -------------------------------------------------------


def _no_space(*_: object) -> None:
    raise BackupError(P.DISK_FULL)


def _fails(place: Place, make: Callable[[], object], problem: BackupProblem) -> None:
    """Nothing half stays, and the good one is still there."""
    before = place.ids()
    with pytest.raises(BackupError) as error:
        make()
    assert error.value.problem is problem, error.value
    assert place.ids() == before
    assert place.is_clean()


def test_a_dump_that_broke_off_is_no_backup(place: Place) -> None:
    """Even when everything else believes that it is complete."""
    place.make()
    tools = place.tools

    class Half(PostgresTools):
        def output(self, *arguments: str, **options: Any) -> Iterator[bytes]:  # type: ignore[override]
            found = b"".join(tools.output(*arguments, **options))  # type: ignore[arg-type]
            yield found if "--version" in arguments else found[: len(found) // 2]

    maker = replace(place.maker, tools=Half(pg_container()))
    _fails(
        place,
        lambda: maker.make(BackupKind.REGULAR, last_tried=datetime.now(UTC)),
        P.TOOLS,
    )


def test_a_disk_that_writes_something_else_is_noticed(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    place.make()
    write = folder_module._Careful.write

    def wrong(self: Any, content: bytes, /) -> int:
        changed = bytearray(content)
        if len(content) > 10_000:
            changed[5_000] ^= 1
        return write(self, bytes(changed))

    monkeypatch.setattr(folder_module._Careful, "write", wrong)
    _fails(place, place.make, P.DAMAGED)


def test_a_file_that_was_copied_badly_is_not_used_by_the_next_one(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first try fails before it has read the file again, and leaves it behind. The next one
    must not believe that it is good."""
    key = place.add_file(b"content" * 5_000)
    write = folder_module._Careful.write

    def wrong(self: Any, content: bytes, /) -> int:
        return write(self, content[:-1] + b"?" if len(content) == 35_016 else content)

    with monkeypatch.context() as patch:
        patch.setattr(folder_module._Careful, "write", wrong)
        patch.setattr(BackupFolder, "seal_contents", _no_space)
        _fails(place, place.make, P.DISK_FULL)

    made = place.make()
    sha = place.folder.contents(made.backup.id).files[key].sha256
    assert b"".join(place.folder.file(key, sha)) == b"content" * 5_000


def test_a_file_that_was_damaged_in_the_folder_is_copied_again(place: Place) -> None:
    """Otherwise no backup would ever be good again."""
    place.add_file(b"a file")
    place.make()
    (path,) = (place.folder.path / "files").rglob("*.sealed")
    _change(path)
    # Not every backup reads all files again. The one of each day does.
    _fails(place, lambda: place.make(tried=False), P.DAMAGED)

    made = place.make(tried=False)

    assert made.copied_files == 1
    assert run(["backup", "check"], settings=place.settings) == 0


def test_a_full_disk_is_noticed_before_and_during(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    place.make()
    with monkeypatch.context() as patch:
        patch.setattr(BackupFolder, "free_bytes", lambda self: make_module.STAYS_FREE)
        written: list[object] = []
        patch.setattr(BackupFolder, "seal", lambda *arguments: written.append(1))
        _fails(place, place.make, P.DISK_FULL)
        assert not written, "it has written although there is no space"

    def full(self: Any, content: bytes, /) -> int:
        with folder_module._disk():
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(folder_module._Careful, "write", full)
    _fails(place, place.make, P.DISK_FULL)


def test_one_that_cannot_be_restored_does_not_count(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    place.make()
    monkeypatch.setattr(
        f"{MAKE}.count_rows", lambda one: {**count_rows(one), "public.complaints": 999}
    )

    # It is read without a problem. Only the test finds it.
    _fails(place, lambda: place.make(tried=False), P.CANNOT_BE_RESTORED)


def test_without_space_for_a_test_it_counts_and_says_so(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_right(*_: object) -> None:
        raise CannotTryError

    monkeypatch.setattr(f"{MAKE}.try_to_restore", no_right)
    made = place.make(tried=False)

    assert made.was_restored is None
    assert details(made.backup.path)["was_restored"] is False


def test_another_version_of_pg_dump_is_refused(place: Place) -> None:
    """Also when it would work: nobody knows whether this server can read its backup."""
    tools = place.tools

    class Old(PostgresTools):
        def output(self, *arguments: str, **options: Any) -> Iterator[bytes]:  # type: ignore[override]
            if "--version" in arguments:
                return iter((b"pg_dump (PostgreSQL) 16.4",))
            return tools.output(*arguments, **options)  # type: ignore[arg-type]

    maker = replace(place.maker, tools=Old(pg_container()))
    _fails(place, lambda: maker.make(BackupKind.REGULAR, last_tried=None), P.TOOLS)


# --- Never two at once ----------------------------------------------------------------------


def test_only_one_at_a_time_and_none_during_a_migration(place: Place) -> None:
    with psycopg.connect(place.source.url.replace("+psycopg", ""), autocommit=True) as other:
        # As a migration or another backup holds it.
        assert other.execute(TAKE).fetchone() == (True,)
        with pytest.raises(SomebodyElseError):
            place.make()
        with pytest.raises(SomebodyElseError):
            command.upgrade(alembic_config(place.source.url), "head")
    # Its connection has ended, and so its lock.
    place.make()
    command.upgrade(alembic_config(place.source.url), "head")


def test_two_that_start_together_give_one_backup(place: Place) -> None:
    results: list[object] = []
    together = threading.Barrier(2)

    def start() -> None:
        together.wait()
        try:
            results.append(place.make().backup.id)
        except SomebodyElseError as error:
            results.append(error.code)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert "BACKUP_OR_MIGRATION_RUNS" in results
    (made,) = place.ids()
    assert made in results and place.is_clean()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends a program at once")
def test_a_program_that_is_stopped_leaves_nothing_behind(place: Place) -> None:
    """A server stops it with SIGTERM, also in the middle of the restore as a test."""
    place.add_file()
    settings = place.settings
    test_database = f"{Address.of(settings).database}_check"
    program = subprocess.Popen(
        [sys.executable, "-m", "app.commands", "backup"],
        env={
            **os.environ,
            "APP_ENV": "test",
            "DATABASE_URL": settings.database_url.get_secret_value(),
            "STORAGE_FOLDER": str(settings.storage_folder),
            "BACKUP_FOLDER": str(settings.backup_folder),
            "BACKUP_KEY_FILE": str(settings.backup_key_file),
            "PG_TOOLS_CONTAINER": pg_container(),
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    def is_there() -> bool:
        with place.source.engine.connect() as connection:
            found = text("SELECT count(*) FROM pg_database WHERE datname = :name")
            return bool(connection.scalar(found, {"name": test_database}))

    for _ in range(300):
        if is_there() or program.poll() is not None:
            break
        time.sleep(0.05)
    program.terminate()
    _, said = program.communicate(timeout=30)

    assert program.returncode == 1 and b"Stopped. There is no new backup." in said
    assert place.ids() == [] and place.is_clean()
    assert not is_there()


def test_what_a_killed_program_has_left_goes_with_the_next_one(place: Place) -> None:
    test_database = f"{Address.of(place.settings).database}_check"
    engine = place.source.engine.execution_options(isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{test_database}"'))
        place.folder.make()
        place.folder.begin("20260101T000000Z-0000")

        place.make()

        assert not connection.scalar(
            text("SELECT count(*) FROM pg_database WHERE datname = :name"), {"name": test_database}
        )
    assert place.is_clean()


# --- A backup that was damaged later --------------------------------------------------------


def _cut(path: Path) -> None:
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])


def _change(path: Path) -> None:
    content = bytearray(path.read_bytes())
    content[-40] ^= 1
    path.write_bytes(bytes(content))


@pytest.mark.parametrize("damage", [_cut, _change, Path.unlink])
@pytest.mark.parametrize("what", ["database.sealed", "contents.sealed", "file"])
def test_a_damaged_backup_is_noticed(
    place: Place, damage: Callable[[Path], None], what: str, capsys: pytest.CaptureFixture[str]
) -> None:
    place.add_file(b"a file" * 1000)
    good, broken = place.make(), place.make()
    assert run(["backup", "check"], settings=place.settings) == 0
    if what == "file":
        (path,) = (place.folder.path / "files").rglob("*.sealed")
    else:
        path = broken.backup.path / what
    damage(path)

    assert run(["backup", "check", broken.backup.id], settings=place.settings) == 1
    said = capsys.readouterr()
    if what != "file":
        assert run(["backup", "check", good.backup.id], settings=place.settings) == 0
    # A backup without one of its two parts is not even in the list.
    is_gone = damage is Path.unlink and what != "file"
    assert ("There is no such backup" if is_gone else "is NOT good") in said.err


def test_the_parts_of_two_backups_cannot_be_mixed(place: Place) -> None:
    first, second = place.make(), place.make()
    shutil.copy(first.backup.path / "database.sealed", second.backup.path / "database.sealed")

    with pytest.raises(BackupError) as error:
        read_everything(
            place.folder,
            place.tools,
            Address.of(place.settings),
            place.folder.contents(second.backup.id),
            files=True,
        )
    assert error.value.problem is P.DAMAGED


# --- Keys -----------------------------------------------------------------------------------


def test_a_wrong_key_is_noticed(place: Place, capsys: pytest.CaptureFixture[str]) -> None:
    place.make()
    path = place.settings.backup_key_file
    assert path is not None
    path.unlink()
    new_key_file(path)

    assert run(["backup", "check"], settings=place.settings) == 1
    assert "was made with the key" in capsys.readouterr().err


def test_a_new_key_takes_over_everything(place: Place) -> None:
    """The old key is needed only until its last backup is gone."""
    key = place.add_file(b"a file")
    old = place.make()
    path = place.settings.backup_key_file
    assert path is not None
    before = path.read_text()
    path.unlink()
    new_key_file(path)
    after = path.read_text()
    path.write_text(after + before)

    new = place.make()
    # Both can be read.
    for made in (old, new):
        assert run(["backup", "check", made.backup.id], settings=place.settings) == 0
    path.write_text(after)
    assert run(["backup", "check", new.backup.id], settings=place.settings) == 0
    assert run(["backup", "check", old.backup.id], settings=place.settings) == 1
    sha = place.folder.contents(new.backup.id).files[key].sha256
    assert b"".join(place.folder.file(key, sha)) == b"a file"


def test_without_a_key_there_is_no_backup_and_the_state_knows(
    place: Place, capsys: pytest.CaptureFixture[str]
) -> None:
    path = place.settings.backup_key_file
    assert path is not None
    path.unlink()

    assert run(["backup"], settings=place.settings) == 1
    assert "The key file cannot be read" in capsys.readouterr().err
    assert place.signs()[BACKUP_FAILED][1] == P.KEY


def test_the_password_and_the_content_go_nowhere_else(place: Place) -> None:
    """Everybody on the computer can read the arguments of a program, and Docker keeps what a
    container writes."""
    at = replace(Address.of(place.settings), password="hunter2-made-up")
    for container in (pg_container(), None):
        if container is None and shutil.which("pg_dump") is None:
            continue
        arguments, environment = PostgresTools(container)._command("pg_dump", at, "a-name")
        assert "hunter2" not in " ".join(arguments)
        assert environment["PGPASSWORD"] == "hunter2-made-up"
        # Nothing of the settings of the app.
        assert not {name for name in environment if re.search("KEY|SECRET|URL", name)}
        if container is not None:
            assert "--log-driver none" in " ".join(arguments)
    assert "hunter2" not in repr(at)


# --- Which ones stay ------------------------------------------------------------------------


def test_old_ones_and_their_files_go_only_after_a_new_good_one(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    lost = place.add_file(b"only in the old one")
    with monkeypatch.context() as patch:
        # The database says what time it is, so an old backup is made by its list.
        def of(age: timedelta) -> Callable[..., Any]:
            return lambda self, **options: contents(self, **{**options, "data_until": NOW - age})

        contents = Contents.__init__
        for age in (40, 35, 3, 2, 1):
            patch.setattr(Contents, "__init__", of(timedelta(days=age)))
            if age == 3:
                with place.source.engine.begin() as connection:
                    connection.execute(text("DELETE FROM evidence_items"))
            place.make(now=NOW - timedelta(days=age))
    ages = [(NOW - one.info.data_until).days for one in place.folder.backups()]
    # The newest three always stay. So the oldest went with the fourth one, and the other with the
    # fifth.
    assert ages == [1, 2, 3]
    assert not list((place.folder.path / "files").rglob("*.sealed")), lost


def test_a_backup_that_does_not_work_deletes_nothing(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    for _ in range(4):
        place.make()
    before = place.ids()
    monkeypatch.setattr(make_module, "to_delete", lambda *_, **__: tuple(before))
    monkeypatch.setattr(BackupFolder, "free_bytes", lambda self: 0)

    _fails(place, place.make, P.DISK_FULL)


def test_when_one_cannot_be_read_no_file_is_deleted(place: Place) -> None:
    """Nobody knows whether it needs them."""
    place.add_file(b"a file")
    first = place.make()
    with place.source.engine.begin() as connection:
        connection.execute(text("DELETE FROM evidence_items"))
    _change(first.backup.path / "contents.sealed")

    place.make()

    assert len(list((place.folder.path / "files").rglob("*.sealed"))) == 1


# --- Files that the app has lost ------------------------------------------------------------


def test_a_lost_file_stays_in_the_backups_and_comes_back(
    place: Place, capsys: pytest.CaptureFixture[str]
) -> None:
    gone, broken, fine = (place.add_file(name) for name in (b"gone", b"broken", b"fine"))
    place.make()
    storage = place.settings.storage_folder
    (storage / gone).unlink()
    # In the same size: only its content says it.
    (storage / broken).write_bytes(b"BROKEN")

    assert run(["backup"], settings=place.settings) == 0
    assert "2 files are lost" in capsys.readouterr().out
    assert place.signs()[LOST_FILES][1] == 2
    assert run(["check-files", "--read-all"], settings=place.settings) == 1
    said = capsys.readouterr().out
    assert f"1 are missing\n  {gone}" in said
    assert f"1 have another size or content\n  {broken}" in said

    assert run(["restore", "files"], settings=place.settings) == 0
    assert "2 files are back" in capsys.readouterr().out
    assert [(storage / key).read_bytes() for key in (gone, broken, fine)] == [
        b"gone",
        b"broken",
        b"fine",
    ]
    assert run(["check-files", "--read-all"], settings=place.settings) == 0
    assert place.signs()[LOST_FILES][1] == 0


def test_a_file_without_a_row_is_found_and_not_deleted(
    place: Place, capsys: pytest.CaptureFixture[str]
) -> None:
    storage = place.settings.storage_folder
    place.add_file()
    for name, age in (("old", 2 * HOUR), ("young", timedelta(0))):
        path = storage / "imports" / f"{name}.csv"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
        moment = (datetime.now(UTC) - age).timestamp()
        os.utime(path, (moment, moment))
    # Not files of the app: a copy for a scan, and one that is being written.
    (storage / ".work" / "x").mkdir(parents=True)
    (storage / ".work" / "x" / "document.pdf").write_bytes(b"x")
    os.utime(storage / ".work" / "x" / "document.pdf", (0, 0))
    # A program was killed while it saved a file.
    (storage / "imports" / "killed.part").write_bytes(b"x")
    os.utime(storage / "imports" / "killed.part", (0, 0))

    assert run(["check-files"], settings=place.settings) == 0
    said = capsys.readouterr().out
    assert "1 have no row in the database\n  imports/old.csv" in said
    assert "1 were only half written\n  killed.part" in said
    assert (storage / "imports" / "old.csv").exists()


def test_a_file_that_is_deleted_meanwhile_is_not_missing(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The regular job deletes a draft while pg_dump runs. Before, this was an alert for 4 hours."""
    draft, kept, lost = place.add_file(), place.add_file(b"kept"), place.add_file(b"lost")
    (place.settings.storage_folder / lost).unlink()
    normal = BackupMaker._save_files

    def later(self: BackupMaker, expected: Any, known: Any) -> Any:
        with place.source.engine.begin() as connection:
            connection.execute(
                text("DELETE FROM evidence_items WHERE storage_key = :key"), {"key": draft}
            )
        (place.settings.storage_folder / draft).unlink()
        return normal(self, expected, known)

    monkeypatch.setattr(BackupMaker, "_save_files", later)
    made = place.make()

    assert made.files.missing == (lost,)
    assert kept in place.folder.contents(made.backup.id).files


def test_a_request_stays_as_long_as_a_backup_that_is_older(place: Place) -> None:
    listed = WrittenDown(place.folder.path)
    old, young = (
        ErasureRequest(
            id=uuid4(),
            organization_id=uuid4(),
            kind=ErasureKind.PERSON,
            record_id=uuid4(),
            requested_at=datetime.now(UTC) - timedelta(days=days),
        )
        for days in (366, 364)
    )
    listed.add([old, young])
    assert place.folder.backups() == []
    place.make()
    assert listed.all() == [young]


@pytest.mark.parametrize(
    ("status", "is_missed"),
    [("available", True), ("checking", True), ("pending", False), ("rejected", False)],
)
def test_which_files_somebody_misses(place: Place, status: str, is_missed: bool) -> None:
    key = place.add_file(status=status)
    (place.settings.storage_folder / key).unlink()

    assert place.make().files.missing == ((key,) if is_missed else ())


# --- The program, and what the state says ---------------------------------------------------


def test_the_program_makes_one_when_it_is_time(place: Place) -> None:
    now = [datetime.now(UTC)]
    program = BackupProgram(place.settings, clock=lambda: now[0])
    try:
        assert program.look() is True
        first = place.folder.backups()[0]
        # Not the time when it was finished: this old the data is.
        assert place.signs()[BACKUP][0] == first.info.data_until
        assert BACKUP_TRIED in place.signs()
        now[0] = first.info.data_until + 4 * HOUR - timedelta(seconds=1)
        assert program.look() is False
        # It gets no younger because somebody has looked at it.
        assert place.signs()[BACKUP][0] == first.info.data_until
        now[0] += timedelta(seconds=1)
        assert program.look() is True
        assert len(place.ids()) == 2

        # Somebody has emptied the folder. The state must not say that there is a backup.
        shutil.rmtree(place.folder.path)
        now[0] = datetime.now(UTC)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(BackupFolder, "free_bytes", lambda self: 0)
            with pytest.raises(BackupError):
                program.look()
            assert BACKUP not in place.signs()
            assert place.signs()[BACKUP_FAILED][1] == P.DISK_FULL
            # It does not try again at once.
            assert program.look() is False
        now[0] += timedelta(minutes=15)
        assert program.look() is True
        assert BACKUP_FAILED not in place.signs()
    finally:
        program.close()


def test_the_state_warns_until_there_is_a_good_one(place: Place) -> None:
    def said() -> dict[tuple[AlertCode, str], Level]:
        facts = replace(look(place.settings, expected_work()), redis=True)
        return {
            (one.code, one.about): one.level
            for one in alerts(facts)
            if one.code in (AlertCode.BACKUP_OLD, AlertCode.FILES_MISSING)
        }

    def age(hours: float) -> None:
        with place.source.engine.begin() as connection:
            connection.execute(
                text("UPDATE background_signs SET seen_at = now() - :age WHERE name = 'backup'"),
                {"age": timedelta(hours=hours)},
            )

    assert said() == {(AlertCode.BACKUP_OLD, ""): Level.CRITICAL}
    key = place.add_file()
    assert run(["backup"], settings=place.settings) == 0
    assert said() == {}
    age(4.99)
    assert said() == {}
    age(5.01)
    assert said() == {(AlertCode.BACKUP_OLD, ""): Level.WARNING}
    age(6.01)
    assert said() == {(AlertCode.BACKUP_OLD, ""): Level.CRITICAL}
    (place.settings.storage_folder / key).unlink()
    assert run(["backup"], settings=place.settings) == 0
    assert said() == {(AlertCode.FILES_MISSING, ""): Level.WARNING}


def test_the_list_and_a_folder_without_backups(
    place: Place, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["backup", "list"], settings=place.settings) == 1
    made = place.make()
    (place.folder.path / "something else").mkdir()
    assert run(["backup", "list"], settings=place.settings) == 0
    said = capsys.readouterr().out
    assert said.count(made.backup.id) == 1 and "too new" not in said


def test_one_of_a_newer_app_is_named_before_anything_stops(
    place: Place, capsys: pytest.CaptureFixture[str]
) -> None:
    """After ``fieldops back`` the old app has backups of a database that it does not know."""
    old, new = place.make(), place.make()
    path = place.folder.path / new.backup.id / "backup.json"
    path.write_text(path.read_text().replace(new.backup.details["revision"], "9999"))
    capsys.readouterr()

    assert run(["backup", "list"], settings=place.settings) == 0
    newest, before = capsys.readouterr().out.splitlines()
    assert "too new for this version of the app (9999)" in newest and "too new" not in before
    assert run(["restore", "newest", "--only-look"], settings=place.settings) == 1
    assert old.backup.id in capsys.readouterr().err
    assert run(["restore", old.backup.id, "--only-look"], settings=place.settings) == 0
