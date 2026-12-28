"""Which files the database expects, and which there are (ADR 0016).

The database and the folder are two things, so one can be ahead of the other: after a restore, after
a disk that lost something, or after an upload that broke off. Nothing here changes anything.
"""

import hashlib
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Connection, select

from app.application.evidence.upload import preview_key
from app.application.knowledge.originals import original_key
from app.domain.evidence.enums import EvidenceStatus, EvidenceType
from app.domain.knowledge.documents import VersionStatus
from app.infrastructure.database.models import EvidenceItem, ImportJob, KnowledgeDocVersion

# Imports and documents save the file before the row, and a slow upload needs its time.
_YOUNG_S = 3600
# Of the workers, and of files that are being written.
_HALF = ".part"
_NOT_OURS = (".work", _HALF)
# The first part of every key. What is anywhere else in the folder is not from the app.
PLACES = ("evidence", "imports", "knowledge")


@dataclass(frozen=True, slots=True, kw_only=True)
class ExpectedFile:
    key: str
    # None: nobody has noted it.
    size: int | None = None
    sha256: str | None = None
    # False: it can be there, and nobody misses it. For example of an upload that has not ended.
    is_needed: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundFiles:
    expected: int
    missing: tuple[str, ...] = ()
    # Another size or content than the row says.
    damaged: tuple[str, ...] = ()
    without_row: tuple[str, ...] = ()

    @property
    def lost(self) -> int:
        """People cannot open these."""
        return len(self.missing) + len(self.damaged)


def _evidence(connection: Connection) -> Iterator[ExpectedFile]:
    file = EvidenceItem
    rows = connection.execute(
        select(
            file.storage_key, file.size_bytes, file.checksum_sha256, file.status, file.evidence_type
        ).execution_options(yield_per=10_000)
    )
    for key, size, sha256, status, kind in rows:
        # The others are still being uploaded, or their files are deleted.
        is_needed = status in (EvidenceStatus.AVAILABLE, EvidenceStatus.CHECKING)
        yield ExpectedFile(key=key, size=size, sha256=sha256, is_needed=is_needed)
        if kind is EvidenceType.PHOTO:
            yield ExpectedFile(key=preview_key(key), is_needed=is_needed)


def _imports(connection: Connection) -> Iterator[ExpectedFile]:
    job = ImportJob
    rows = connection.execute(
        select(job.storage_key, job.size_bytes, job.checksum_sha256).where(job.purged_at.is_(None))
    )
    for key, size, sha256 in rows:
        yield ExpectedFile(key=key, size=size, sha256=sha256)


def _documents(connection: Connection) -> Iterator[ExpectedFile]:
    version = KnowledgeDocVersion
    rows = connection.execute(
        select(
            version.storage_key, version.size_bytes, version.checksum_sha256, version.status
        ).where(version.file_deleted_at.is_(None))
    )
    for key, size, sha256, status in rows:
        is_needed = status is not VersionStatus.REJECTED
        yield ExpectedFile(key=key, size=size, sha256=sha256, is_needed=is_needed)
        # The copy that people open. Some documents have none, and the app says so.
        yield ExpectedFile(key=original_key(key), is_needed=False)


# By the table whose column ``storage_key`` it reads. A test finds a table that is not here.
SOURCES = {
    EvidenceItem.__tablename__: _evidence,
    ImportJob.__tablename__: _imports,
    KnowledgeDocVersion.__tablename__: _documents,
}


def expected_files(connection: Connection) -> dict[str, ExpectedFile]:
    return {file.key: file for source in SOURCES.values() for file in source(connection)}


def files_in(folder: Path) -> dict[str, tuple[int, int]]:
    """By key: the size, and when it was written, in nanoseconds."""
    found = {}
    for path in folder.rglob("*") if folder.is_dir() else ():
        place = path.relative_to(folder)
        if place.parts[0] in _NOT_OURS or path.suffix in _NOT_OURS or not path.is_file():
            continue
        try:
            state = path.stat()
        except FileNotFoundError:
            continue  # Deleted meanwhile.
        found[place.as_posix()] = (state.st_size, state.st_mtime_ns)
    return found


def half_written(folder: Path, *, older_than_s: float) -> list[Path]:
    """A program that is killed while it saves a file leaves the first half. Nobody ever reads it,
    and no row knows it."""
    before = time.time() - older_than_s
    found = []
    for path in folder.rglob(f"*{_HALF}") if folder.is_dir() else ():
        if path.relative_to(folder).parts[0] not in PLACES:
            continue
        try:
            if path.is_file() and path.stat().st_mtime < before:
                found.append(path)
        except FileNotFoundError:
            continue  # It is whole now, and has its name.
    return sorted(found)


def sha256_of(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def compare(
    expected: Mapping[str, ExpectedFile],
    folder: Path,
    *,
    read_all: bool = False,
) -> FoundFiles:
    """Sizes are always compared, and with ``read_all`` the contents too."""
    there = files_in(folder)
    missing, damaged = [], []
    for key, file in expected.items():
        if not file.is_needed:
            continue
        if key not in there:
            missing.append(key)
        elif (file.size is not None and there[key][0] != file.size) or (
            read_all and file.sha256 is not None and sha256_of(folder / key) != file.sha256
        ):
            damaged.append(key)
    young = time.time_ns() - _YOUNG_S * 1_000_000_000
    without_row = [key for key, (_, at) in there.items() if key not in expected and at < young]
    return FoundFiles(
        expected=sum(file.is_needed for file in expected.values()),
        missing=tuple(sorted(missing)),
        damaged=tuple(sorted(damaged)),
        without_row=tuple(sorted(without_row)),
    )
