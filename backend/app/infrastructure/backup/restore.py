"""Brings the app back from a backup, into an empty place (ADR 0016).

There is one way: everything into a new, empty database and an empty folder. What is there is never
overwritten, so a mistake cannot make a loss larger, and what is left of the old data can be looked
at later.

Everything is checked before anything is written. First come the files, and then the database: when
it breaks off before the end, the database is still empty, and the same command can be used again.
"""

import shutil
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psycopg
import redis
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.domain.backups import BackupError, BackupProblem
from app.infrastructure.backup.check import read_everything, restore_database
from app.infrastructure.backup.folder import BackupFolder, Contents, SavedBackup
from app.infrastructure.backup.make import STAYS_FREE
from app.infrastructure.backup.postgres import Address, PostgresTools
from app.infrastructure.backup.settle import Settled, protect_the_audit, settle
from app.infrastructure.backup.written_down import WrittenDown
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.migrations import knows, upgrade
from app.infrastructure.database.models import Erasure
from app.infrastructure.database.rights import EMPTY_DATABASE, OWNER, give_rights
from app.infrastructure.retention.erasing import Eraser
from app.infrastructure.storage.inventory import FoundFiles, compare, expected_files, files_in
from app.infrastructure.storage.local import LocalFileStorage


class NotEmptyError(Exception):
    """There is something where the backup should go. ``text`` says what."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ErasedAgain:
    """Deletions on request, after a restore (ADR 0016)."""

    count: int
    # Complaints that are open again. Their words go when somebody has ended them.
    waits_for: tuple[str, ...] = ()
    # The database knows them, and the folder does not. So the folder may miss newer ones too.
    not_written_down: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class Restored:
    backup: SavedBackup
    data_until: datetime
    files: int
    # Compared with the database, after everything.
    found: FoundFiles
    settled: Settled
    erased: ErasedAgain


@dataclass(frozen=True, slots=True, kw_only=True)
class Restorer:
    settings: Settings
    folder: BackupFolder
    tools: PostgresTools
    workflow_events: Collection[str]
    say: Callable[[str], None] = print

    @property
    def _at(self) -> Address:
        return Address.of(self.settings)

    @property
    def _storage(self) -> Path:
        return self.settings.storage_folder

    def restore(self, wanted: str, *, empty_redis: bool) -> Restored:
        """Raises ``BackupError`` or ``NotEmptyError``."""
        backup = self.folder.find(wanted)
        self.say(
            f"Backup {backup.id}: everything until {backup.info.data_until:%Y-%m-%d %H:%M} UTC."
        )
        self.say("1 of 4: checking the backup, and the place for it. Nothing is changed.")
        contents = self.folder.contents(backup.id)
        self._look_before(contents, empty_redis=empty_redis)
        read_everything(self.folder, self.tools, self._at, contents, files=True)

        self.say(f"2 of 4: {len(contents.files)} files.")
        self.bring_files(contents, contents.files)

        self.say("3 of 4: the database.")
        self._forget_messages()
        restore_database(self.folder, self.tools, self._at, contents)

        self.say("4 of 4: what must be put right.")
        # From an older version of the app. Changes nothing when it is the same.
        upgrade(self.settings)
        setup_checkpointer(self.settings)
        with self._at.connect() as connection:
            protect_the_audit(connection)
        engine = build_engine(self.settings)
        try:
            settled = settle(
                build_session_factory(engine),
                backup=backup.id,
                data_until=contents.data_until,
                workflow_events=self.workflow_events,
            )
            # Before any program of the app can use it.
            erased = self._erase_again(build_session_factory(engine))
            with engine.begin() as connected:
                give_rights(connected)
            with engine.connect() as connected:
                found = compare(expected_files(connected), self._storage)
        finally:
            engine.dispose()
        return Restored(
            backup=backup,
            data_until=contents.data_until,
            files=len(contents.files),
            found=found,
            settled=settled,
            erased=erased,
        )

    def _erase_again(self, sessions: sessionmaker[Session]) -> ErasedAgain:
        """The backup has the data of people who have asked for its deletion since then."""
        requests = WrittenDown(self.folder.path).all()
        eraser = Eraser(sessions, LocalFileStorage(self._storage))
        with sessions() as session:
            not_written_down = set(session.scalars(select(Erasure.id))) - {
                one.id for one in requests
            }
        eraser.save(requests)
        with sessions() as session:
            # The backup can know some of them as done, and then their data is not in it.
            ids = session.scalars(
                select(Erasure.id)
                .where(Erasure.finished_at.is_(None))
                .order_by(Erasure.requested_at, Erasure.kind)
            ).all()
        waits_for: list[str] = []
        for erasure_id in ids:
            waits_for += eraser.carry_out(erasure_id).waits_for
        return ErasedAgain(
            count=len(ids), waits_for=tuple(waits_for), not_written_down=len(not_written_down)
        )

    # --- Before ---------------------------------------------------------------------------

    def _look_before(self, contents: Contents, *, empty_redis: bool) -> None:
        if not knows(self.settings, contents.revision):
            raise BackupError(
                BackupProblem.CANNOT_BE_RESTORED,
                f"The database of the backup has the version {contents.revision}, and this app does"
                " not know it. Use the version of the app that made the backup, or a newer one.",
            )
        self._look_at_the_database(contents)
        self._look_at_the_files(contents)
        self._look_at_redis(empty_redis=empty_redis)

    def _look_at_the_database(self, contents: Contents) -> None:
        try:
            with self._at.connect() as connection:
                version = connection.info.server_version
                tables = connection.execute(
                    "SELECT count(*) FROM pg_tables"
                    " WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
                ).fetchone()
                is_alone = _is_alone(connection)
                extensions = _possible_extensions(connection)
                roles = {
                    name
                    for (name,) in connection.execute("SELECT rolname FROM pg_roles").fetchall()
                }
        except psycopg.OperationalError as error:
            raise BackupError(
                BackupProblem.DATABASE_AWAY,
                "The database of DATABASE_URL cannot be reached. It must be there, and be empty.",
            ) from error
        if tables is None or tables[0]:
            raise NotEmptyError(
                "The database of DATABASE_URL has tables already. A backup goes only into an empty"
                " one: make a new database, and set DATABASE_URL to it. The old one stays as it is."
            )
        if not is_alone:
            raise NotEmptyError(
                "Another program uses this database. Stop the app, the workers, beat and the"
                " dispatcher first."
            )
        if version // 10_000 != contents.postgres // 10_000:
            raise BackupError(
                BackupProblem.CANNOT_BE_RESTORED,
                f"The backup is from PostgreSQL {contents.postgres // 10_000}, and this server is"
                f" {version // 10_000}.",
            )
        self.tools.check_version(self._at, version)
        if missing := sorted(set(contents.extensions) - extensions):
            raise BackupError(
                BackupProblem.CANNOT_BE_RESTORED,
                f"This user of the database may not add {', '.join(missing)}. On a server, the new"
                f" database must be a copy of {EMPTY_DATABASE}, and DATABASE_URL the one of"
                f" {OWNER}.",
            )
        if missing := sorted(set(contents.roles) - roles):
            raise BackupError(
                BackupProblem.CANNOT_BE_RESTORED,
                f"These users of the database must be made first: {', '.join(missing)}.",
            )

    def _look_at_the_files(self, contents: Contents) -> None:
        there = files_in(self._storage)
        # Those of this backup are from a restore that broke off.
        strange = [key for key, (size, _) in there.items() if not _is(contents, key, size)]
        if strange:
            raise NotEmptyError(
                f"STORAGE_FOLDER has {len(strange)} files that are not in this backup. Files go"
                " only into an empty folder: set it to a new one. The old one stays as it is."
            )
        needed = sum(file.size for key, file in contents.files.items() if key not in there)
        try:
            self._storage.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(self._storage).free
        except OSError as error:
            raise BackupError(BackupProblem.FILES, "STORAGE_FOLDER cannot be used.") from error
        if free < needed + STAYS_FREE:
            raise BackupError(BackupProblem.DISK_FULL)

    def _look_at_redis(self, *, empty_redis: bool) -> None:
        try:
            with _redis(self.settings) as client:
                size = client.dbsize()
        except (redis.RedisError, OSError):
            raise NotEmptyError(
                "Redis cannot be reached, so nobody knows whether it is empty. Start it first."
            ) from None
        if size and not empty_redis:
            raise NotEmptyError(
                "Redis is not empty. Its messages belong to another moment of the database, and"
                " would only fail. Add --empty-redis, and they are deleted."
            )

    # --- Doing ----------------------------------------------------------------------------

    def bring_files(
        self, contents: Contents, keys: Collection[str], *, damaged: Collection[str] = ()
    ) -> int:
        """Those that are not there in the right size, and the ``damaged`` ones, whose size can be
        right. How many were written."""
        storage, there = LocalFileStorage(self._storage), files_in(self._storage)
        written = 0
        for key in keys:
            is_there = key in there and _is(contents, key, there[key][0])
            if is_there and key not in damaged:
                continue
            # Its content was compared when its last piece came.
            storage.save(key, b"".join(self.folder.file(key, contents.files[key].sha256)))
            written += 1
        return written

    def _forget_messages(self) -> None:
        with _redis(self.settings) as client:
            client.flushdb()


def _possible_extensions(connection: psycopg.Connection) -> set[str]:
    """Those that are there, or that this user may add."""
    rows = connection.execute(
        "SELECT e.name FROM pg_available_extension_versions e"
        " JOIN pg_roles r ON r.rolname = current_user"
        " WHERE r.rolsuper OR e.trusted"
        " UNION SELECT extname FROM pg_extension"
    ).fetchall()
    connection.rollback()
    return {name for (name,) in rows}


def _is_alone(connection: psycopg.Connection) -> bool:
    """Whether nobody else is connected. A check of Docker comes for a moment, so it looks again."""
    for _ in range(5):
        others = connection.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
            " AND pid <> pg_backend_pid() AND backend_type = 'client backend'"
        ).fetchone()
        # Otherwise the same transaction sees the same list again.
        connection.rollback()
        if others is not None and not others[0]:
            return True
        time.sleep(0.5)
    return False


def _is(contents: Contents, key: str, size: int) -> bool:
    return key in contents.files and contents.files[key].size == size


def _redis(settings: Settings) -> redis.Redis:
    url = settings.redis_url.get_secret_value()
    return redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=10)
