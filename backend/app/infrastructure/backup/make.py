"""Makes one backup, checks it, and deletes the old ones (ADR 0016).

First the database and then the files. A file is saved together with its row, and it never changes.
So every file that the database expects at its moment is still there a little later, unless it was
deleted on purpose in between. The other way round, the newest rows would have no files.
"""

import logging
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.domain.backups import (
    BackupError,
    BackupInfo,
    BackupKind,
    BackupProblem,
    should_try_restore,
    to_delete,
)
from app.infrastructure.backup.check import (
    CannotTryError,
    DamagedFileError,
    count_rows,
    drop_test_database,
    read_everything,
    try_to_restore,
)
from app.infrastructure.backup.folder import (
    BackupFolder,
    Contents,
    SavedBackup,
    StoredFile,
    new_id,
)
from app.infrastructure.backup.postgres import Address, PostgresTools
from app.infrastructure.backup.written_down import WrittenDown
from app.infrastructure.database.one_at_a_time import TAKE, SomebodyElseError
from app.infrastructure.storage.inventory import (
    ExpectedFile,
    FoundFiles,
    compare,
    expected_files,
    files_in,
    sha256_of,
)

logger = logging.getLogger(__name__)

# PostgreSQL runs on the same disk today. When it is full, PostgreSQL stops.
STAYS_FREE = 1024**3
_PIECE = 1024 * 1024

_ROLES = """
    SELECT DISTINCT pg_get_userbyid(a.grantee) FROM (
        SELECT (aclexplode(relacl)).grantee, relowner AS owner FROM pg_class
        UNION ALL SELECT (aclexplode(nspacl)).grantee, nspowner FROM pg_namespace
    ) a
    JOIN pg_roles r ON r.oid = a.grantee
    WHERE a.grantee <> a.owner AND r.rolname !~ '^pg_'
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class MadeBackup:
    backup: SavedBackup
    files: FoundFiles
    copied_files: int
    deleted: tuple[str, ...]
    # None: it was not its turn, or there was no space for it.
    was_restored: bool | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _Seen:
    """The database at the moment of the backup."""

    contents: Contents
    expected: Mapping[str, ExpectedFile]
    database_bytes: int


@contextmanager
def _alone(at: Address) -> Iterator[None]:
    with at.connect(autocommit=True) as connection:
        row = connection.execute(TAKE).fetchone()
        if row is None or not row[0]:
            raise SomebodyElseError()
        yield


def _connected[T](work: Callable[[], T]) -> T:
    try:
        return work()
    except psycopg.OperationalError as error:
        raise BackupError(BackupProblem.DATABASE_AWAY) from error


@dataclass(frozen=True, slots=True, kw_only=True)
class BackupMaker:
    at: Address
    folder: BackupFolder
    storage: Path
    tools: PostgresTools
    keep_days: int

    def make(
        self, kind: BackupKind, *, last_tried: datetime | None, now: datetime | None = None
    ) -> MadeBackup:
        """Raises ``BackupError``, or ``SomebodyElseError``."""
        now = now or datetime.now(UTC)
        return _connected(lambda: self._make(kind, last_tried, now))

    def _make(self, kind: BackupKind, last_tried: datetime | None, now: datetime) -> MadeBackup:
        with _alone(self.at):
            self.folder.make()
            self.folder.tidy_up()
            drop_test_database(self.at)
            earlier = self.folder.backups()
            self.folder.begin(backup_id := new_id(now))
            try:
                size = self._look_before(earlier)
                seen = self._save_database(backup_id)
                known = self._known_files(earlier)
                files, stored, copied = self._save_files(seen.expected, known)
                contents = _with_files(seen.contents, stored, seen.expected)
                self.folder.seal_contents(contents)
                # From here on everything is read from the disk again.
                contents = self.folder.contents(backup_id)
                try_it = should_try_restore(kind, last_tried, now=now)
                self._read_again(contents, all_files=try_it, copied=copied)
                was_restored = self._try_restore(contents, size) if try_it else None
                backup = self.folder.finish(
                    BackupInfo(
                        id=backup_id,
                        kind=kind,
                        data_until=contents.data_until,
                        was_restored=bool(was_restored),
                    ),
                    {
                        "revision": contents.revision,
                        "postgres": contents.postgres,
                        "extensions": dict(contents.extensions),
                        "database_bytes": seen.database_bytes,
                        "files": len(contents.files),
                        "files_bytes": sum(one.size for one in contents.files.values()),
                    },
                )
            except BaseException:
                self.folder.tidy_up()
                raise
            deleted = self._delete_old(now)
        return MadeBackup(
            backup=backup,
            files=files,
            copied_files=len(copied),
            deleted=deleted,
            was_restored=was_restored,
        )

    # --- The database ---------------------------------------------------------------------

    def _look_before(self, earlier: list[SavedBackup]) -> int:
        """The size of the database. A disk that is too full is noticed before anything is
        written."""
        with self.at.connect() as connection:
            version = connection.info.server_version
            row = connection.execute("SELECT pg_database_size(current_database())").fetchone()
        self.tools.check_version(self.at, version)
        size = int(row[0]) if row else 0
        # The first one is compressed too, and so never larger than the database.
        needed = size
        if earlier:
            needed = int(int(earlier[0].details.get("database_bytes", size)) * 1.5)
        if self.folder.free_bytes() < needed + STAYS_FREE:
            raise BackupError(BackupProblem.DISK_FULL)
        return size

    def _save_database(self, backup_id: str) -> _Seen:
        """The lists and pg_dump see the database at the same moment."""
        engine = create_engine("postgresql+psycopg://", creator=self.at.connect, poolclass=NullPool)
        with engine.connect().execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True
        ) as shared:
            # Everything below is one transaction.
            connection = shared.connection.driver_connection
            assert isinstance(connection, psycopg.Connection)  # noqa: S101 - for the types
            row = connection.execute("SELECT pg_export_snapshot(), now()").fetchone()
            assert row is not None  # noqa: S101 - it always gives one row
            snapshot, data_until = row
            contents = Contents(
                id=backup_id,
                data_until=data_until,
                revision=_revision(connection),
                postgres=connection.info.server_version,
                extensions=dict(
                    connection.execute("SELECT extname, extversion FROM pg_extension").fetchall()
                ),
                roles=tuple(name for (name,) in connection.execute(_ROLES).fetchall()),
                rows=count_rows(connection),
                files={},
                missing_files=(),
            )
            expected = expected_files(shared)
            database_bytes = self.folder.seal_database(
                backup_id,
                self.tools.output(
                    self.at,
                    "pg_dump",
                    "--format=custom",
                    "--compress=zstd:3",
                    f"--snapshot={snapshot}",
                    # A heavy lock of somebody else must not hold it up for hours.
                    "--lock-wait-timeout=60s",
                ),
            )
        engine.dispose()
        return _Seen(contents=contents, expected=expected, database_bytes=database_bytes)

    # --- The files ------------------------------------------------------------------------

    def _known_files(self, earlier: list[SavedBackup]) -> Mapping[str, StoredFile]:
        """Of the newest one. Without it, everything is only read once more."""
        if not earlier:
            return {}
        try:
            return self.folder.contents(earlier[0].id).files
        except BackupError:
            return {}

    def _save_files(
        self, expected: Mapping[str, ExpectedFile], known: Mapping[str, StoredFile]
    ) -> tuple[FoundFiles, dict[str, StoredFile], set[str]]:
        """Copies what is new. A file that the app has lost stays in the backups, as long as the
        database expects it."""
        there = files_in(self.storage)
        found = compare(expected, self.storage)
        damaged = set(found.damaged)
        stored: dict[str, StoredFile] = {}
        copied: set[str] = set()
        for key, file in expected.items():
            before = known.get(key)
            if before is not None and not self.folder.has_file(key, before.sha256):
                before = self._sealed_again(key, before)
                copied.add(key)
            now = there.get(key)
            if now is None or key in damaged:
                if before is not None:
                    stored[key] = before
                continue
            size, at_ns = now
            if before is not None and (before.size, before.at_ns) == (size, at_ns):
                stored[key] = before
                continue
            path = self.storage / key
            try:
                sha256 = sha256_of(path)
                if file.sha256 is not None and sha256 != file.sha256:
                    damaged.add(key)
                    if before is not None:
                        stored[key] = before
                    continue
                if self.folder.free_bytes() < size + STAYS_FREE:
                    raise BackupError(BackupProblem.DISK_FULL)
                # Also when it is there. It is in no good backup, so nobody has ever read that one:
                # it can be from a try that has failed.
                self.folder.add_file(key, sha256, _pieces(path))
                copied.add(key)
            except FileNotFoundError:
                continue  # Deleted meanwhile, on purpose.
            except OSError as error:
                raise BackupError(BackupProblem.FILES) from error
            stored[key] = StoredFile(size=size, sha256=sha256, at_ns=at_ns)
        found = FoundFiles(
            expected=found.expected,
            missing=self._still_missed(found.missing),
            damaged=tuple(sorted(damaged)),
            without_row=found.without_row,
        )
        return found, stored, copied

    def _still_missed(self, missing: tuple[str, ...]) -> tuple[str, ...]:
        """The list is as old as this backup. A file that was deleted on purpose since then is
        missed by nobody."""
        if not missing:
            return ()
        engine = create_engine("postgresql+psycopg://", creator=self.at.connect, poolclass=NullPool)
        with engine.connect() as connection:
            now = expected_files(connection)
        engine.dispose()
        return tuple(key for key in missing if key in now and now[key].is_needed)

    def _sealed_again(self, key: str, file: StoredFile) -> StoredFile | None:
        """With the key of today, so that the old key is not needed for ever. None: it is gone."""
        try:
            self.folder.add_file(key, file.sha256, self.folder.file(key, file.sha256))
        except BackupError as error:
            if error.problem in (BackupProblem.DISK_FULL, BackupProblem.FILES):
                raise
            return None
        return file

    # --- Checking and deleting ------------------------------------------------------------

    def _read_again(self, contents: Contents, *, all_files: bool, copied: set[str]) -> None:
        try:
            read_everything(self.folder, self.tools, self.at, contents, files=all_files, new=copied)
        except DamagedFileError as error:
            # Gone from here, so the next try copies it again from the app. Otherwise there would
            # never be a good backup again.
            self.folder.forget_file(error.key, error.sha256)
            raise

    def _try_restore(self, contents: Contents, size: int) -> bool | None:
        try:
            if self.folder.free_bytes() < 2 * size + STAYS_FREE:
                raise CannotTryError
            try_to_restore(self.folder, self.tools, self.at, contents)
        except CannotTryError:
            # It was read, and so it counts. The state says when this lasts too long.
            logger.warning("a backup could not be restored in a test")
            return None
        return True

    def _delete_old(self, now: datetime) -> tuple[str, ...]:
        """Only after a new one that is good. A problem here does not make it worse."""
        backups = {one.id: one for one in self.folder.backups()}
        old = to_delete([one.info for one in backups.values()], now=now, keep_days=self.keep_days)
        try:
            for backup_id in old:
                self.folder.delete(backups[backup_id])
            self.folder.delete_files_of_nobody()
            left = self.folder.backups()
            WrittenDown(self.folder.path).delete_old(
                now=now, oldest_backup=left[-1].info.data_until if left else None
            )
        except BackupError as error:
            logger.warning("old backups were not deleted", extra={"problem": error.problem.name})
        return old


def _revision(connection: psycopg.Connection) -> str:
    row = connection.execute("SELECT to_regclass('public.alembic_version')").fetchone()
    if row is None or row[0] is None:
        raise BackupError(BackupProblem.DATABASE_AWAY, "This database has no tables of the app.")
    rows = connection.execute("SELECT version_num FROM public.alembic_version").fetchall()
    if len(rows) != 1:
        raise BackupError(BackupProblem.UNEXPECTED, "The version of the database is not clear.")
    return str(rows[0][0])


def _with_files(
    contents: Contents, stored: Mapping[str, StoredFile], expected: Mapping[str, ExpectedFile]
) -> Contents:
    missing = (key for key, one in expected.items() if one.is_needed and key not in stored)
    return Contents(
        id=contents.id,
        data_until=contents.data_until,
        revision=contents.revision,
        postgres=contents.postgres,
        extensions=contents.extensions,
        roles=contents.roles,
        rows=contents.rows,
        files=stored,
        missing_files=tuple(sorted(missing)),
    )


def _pieces(path: Path) -> Iterator[bytes]:
    with path.open("rb") as file:
        while piece := file.read(_PIECE):
            yield piece
