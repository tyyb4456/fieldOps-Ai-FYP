"""The folder of the backups (ADR 0016).

    20261228T060000Z-1f3a/      one backup. It has this name only after it was checked
        backup.json             what it is. Everybody may read it: numbers, times and versions
        database.sealed         pg_dump, with the checkpoints of the workflow
        contents.sealed         the rows of each table, and the files that belong to it
    files/1f/1f3a....sealed     each file of the app once, for all backups that need it
    erasures/                   what must be deleted again after a restore (``written_down``)
    .part-...                   being made, or left behind by one that broke off

A file of the app never changes under its name, so it is copied only once. Its name here is made
from the key, its place and its content. So after a change of the key everything is copied again,
and the old key is needed only as long as the old backups are there.
"""

import hashlib
import json
import os
import secrets
import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.domain.backups import BackupError, BackupInfo, BackupKind, BackupProblem
from app.infrastructure.backup.sealed import (
    Key,
    Keys,
    SealError,
    SealingWriter,
    WrongKeyError,
    opened,
)

FORMAT = 1
INFO = "backup.json"
DATABASE = "database.sealed"
CONTENTS = "contents.sealed"
_FILES = "files"
_PART = ".part-"
_OLD = ".deleted-"


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredFile:
    """One file of the app in a backup. ``at_ns`` is when the app wrote it."""

    size: int
    sha256: str
    at_ns: int


@dataclass(frozen=True, slots=True, kw_only=True)
class Contents:
    """What must be there after a restore."""

    id: str
    data_until: datetime
    # The version of the database, as Alembic names it.
    revision: str
    postgres: int
    extensions: Mapping[str, str]
    # Besides the owner. They have rights, so they must be there before a restore.
    roles: tuple[str, ...]
    # Of each table, with its schema.
    rows: Mapping[str, int]
    # By the place in the storage of the app.
    files: Mapping[str, StoredFile]
    # The database expected them, and they were not there, also not in an older backup.
    missing_files: tuple[str, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "data_until": self.data_until.isoformat(),
            "revision": self.revision,
            "postgres": self.postgres,
            "extensions": dict(self.extensions),
            "roles": list(self.roles),
            "rows": dict(self.rows),
            "files": {key: [one.size, one.sha256, one.at_ns] for key, one in self.files.items()},
            "missing_files": list(self.missing_files),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Contents":
        return cls(
            id=data["id"],
            data_until=datetime.fromisoformat(data["data_until"]),
            revision=data["revision"],
            postgres=data["postgres"],
            extensions=data["extensions"],
            roles=tuple(data["roles"]),
            rows=data["rows"],
            files={
                key: StoredFile(size=size, sha256=sha256, at_ns=at_ns)
                for key, (size, sha256, at_ns) in data["files"].items()
            },
            missing_files=tuple(data["missing_files"]),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedBackup:
    """One in the folder, as its ``backup.json`` says. Only a check proves it."""

    info: BackupInfo
    path: Path
    details: Mapping[str, Any]

    @property
    def id(self) -> str:
        return self.info.id


def new_id(now: datetime) -> str:
    return f"{now.astimezone(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}"


@contextmanager
def _disk() -> Iterator[None]:
    try:
        yield
    except OSError as error:
        full = error.errno in (28, 122) or getattr(error, "winerror", None) == 112
        problem = BackupProblem.DISK_FULL if full else BackupProblem.FILES
        raise BackupError(problem) from error


def _saved_for_good(path: Path) -> None:
    """What the system has only in its memory is lost when the power goes."""
    if os.name == "nt":
        return  # Windows cannot do it for folders, and the files are done one by one.
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class BackupFolder:
    def __init__(self, folder: Path, keys: Keys) -> None:
        self.path = folder
        self.keys = keys

    # --- Looking --------------------------------------------------------------------------

    def backups(self) -> list[SavedBackup]:
        """The newest first. What has no readable ``backup.json`` is no backup."""
        with _disk():
            found = [] if not self.path.is_dir() else list(self.path.iterdir())
        backups = []
        for path in found:
            if path.name.startswith("."):
                continue
            try:
                details = json.loads((path / INFO).read_text(encoding="utf-8"))
                info = BackupInfo(
                    id=details["id"],
                    kind=BackupKind(details["kind"]),
                    data_until=datetime.fromisoformat(details["data_until"]),
                    was_restored=bool(details["was_restored"]),
                )
                if info.id != path.name or details["format"] != FORMAT:
                    continue
                complete = all((path / name).is_file() for name in (DATABASE, CONTENTS))
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if complete:
                backups.append(SavedBackup(info=info, path=path, details=details))
        return sorted(backups, key=lambda one: one.info.data_until, reverse=True)

    def find(self, wanted: str) -> SavedBackup:
        """``newest``, or an ID."""
        for backup in self.backups():
            if wanted in ("newest", backup.id):
                return backup
        raise BackupError(BackupProblem.FILES, "There is no such backup in BACKUP_FOLDER.")

    def make(self) -> None:
        """Only for whoever writes into it: a wrong path must not look like an empty folder."""
        with _disk():
            self.path.mkdir(parents=True, exist_ok=True)

    def free_bytes(self) -> int:
        with _disk():
            return shutil.disk_usage(self.path).free

    # --- Sealed files ---------------------------------------------------------------------

    def seal(self, path: Path, name: str, content: Iterator[bytes]) -> None:
        """An error of ``content`` goes through."""
        with _disk():
            file = path.open("wb")
        with file:
            writer = SealingWriter(_Careful(file), self.keys.current, name)
            for piece in content:
                writer.write(piece)
            writer.finish()
            with _disk():
                file.flush()
                os.fsync(file.fileno())

    def open(self, path: Path, name: str) -> Iterator[bytes]:
        """Raises ``BackupError`` when it is not exactly what was written."""
        try:
            with path.open("rb") as file:
                yield from opened(file, self.keys, name)
        except WrongKeyError as error:
            raise BackupError(BackupProblem.KEY, str(error)) from None
        except SealError as error:
            raise BackupError(BackupProblem.DAMAGED, str(error)) from None
        except FileNotFoundError:
            raise BackupError(BackupProblem.DAMAGED, "A part of the backup is missing.") from None
        except OSError as error:
            raise BackupError(BackupProblem.FILES) from error

    def place_of_backup(self, backup_id: str) -> Path:
        """Also while it is being made."""
        unfinished = self.path / f"{_PART}{backup_id}"
        return unfinished if unfinished.is_dir() else self.path / backup_id

    def database(self, backup_id: str) -> Iterator[bytes]:
        path = self.place_of_backup(backup_id) / DATABASE
        return self.open(path, f"{backup_id}/database")

    def seal_database(self, backup_id: str, content: Iterator[bytes]) -> int:
        """Returns how large it is in the folder."""
        path = self.place_of_backup(backup_id) / DATABASE
        self.seal(path, f"{backup_id}/database", content)
        return path.stat().st_size

    def contents(self, backup_id: str) -> Contents:
        path = self.place_of_backup(backup_id) / CONTENTS
        text = b"".join(self.open(path, f"{backup_id}/contents"))
        try:
            contents = Contents.from_json(json.loads(text))
        except (ValueError, KeyError, TypeError):
            raise BackupError(BackupProblem.DAMAGED) from None
        if contents.id != backup_id:
            raise BackupError(BackupProblem.DAMAGED)
        return contents

    def seal_contents(self, contents: Contents) -> None:
        path = self.place_of_backup(contents.id) / CONTENTS
        text = json.dumps(contents.to_json()).encode()
        self.seal(path, f"{contents.id}/contents", iter((text,)))

    # --- The files of the app -------------------------------------------------------------

    @staticmethod
    def _place(root: Path, key: Key, name: str, sha256: str) -> Path:
        parts = key.fingerprint, name.encode(), sha256.encode()
        made = hashlib.sha256(b"\0".join(parts)).hexdigest()
        return root / _FILES / made[:2] / f"{made}.sealed"

    def place_of(self, name: str, sha256: str) -> Path | None:
        """Where this file is, sealed with any key that we have. None: nowhere."""
        for key in (self.keys.current, *self.keys.older):
            path = self._place(self.path, key, name, sha256)
            if path.is_file():
                return path
        return None

    def has_file(self, name: str, sha256: str) -> bool:
        """With the key of today."""
        return self._place(self.path, self.keys.current, name, sha256).is_file()

    def add_file(self, name: str, sha256: str, content: Iterator[bytes]) -> None:
        path = self._place(self.path, self.keys.current, name, sha256)
        with _disk():
            path.parent.mkdir(parents=True, exist_ok=True)
        unfinished = path.with_suffix(".part")
        self.seal(unfinished, f"file/{sha256}", content)
        with _disk():
            os.replace(unfinished, path)

    def forget_file(self, name: str, sha256: str) -> None:
        path = self.place_of(name, sha256)
        if path is not None:
            with _disk():
                path.unlink()

    def file(self, name: str, sha256: str) -> Iterator[bytes]:
        path = self.place_of(name, sha256)
        if path is None:
            raise BackupError(BackupProblem.DAMAGED, "A file of the backup is missing.")
        digest = hashlib.sha256()
        for piece in self.open(path, f"file/{sha256}"):
            digest.update(piece)
            yield piece
        if digest.hexdigest() != sha256:
            raise BackupError(BackupProblem.DAMAGED, "A file of the backup has another content.")

    # --- Making and deleting --------------------------------------------------------------

    def tidy_up(self) -> None:
        """What one that broke off has left. Only for who holds the lock."""
        with _disk():
            for path in self.path.glob(".*"):
                if path.name.startswith((_PART, _OLD)):
                    shutil.rmtree(path)
            for path in (self.path / _FILES).glob("*/*.part"):
                path.unlink()

    def begin(self, backup_id: str) -> None:
        with _disk():
            (self.path / f"{_PART}{backup_id}").mkdir()

    def finish(self, info: BackupInfo, details: Mapping[str, Any]) -> SavedBackup:
        """From now on it is a backup."""
        path = self.place_of_backup(info.id)
        written = {
            "format": FORMAT,
            "id": info.id,
            "kind": info.kind.value,
            "data_until": info.data_until.isoformat(),
            "was_restored": info.was_restored,
            "key": self.keys.current.fingerprint.hex(),
            **details,
        }
        with _disk():
            with (path / INFO).open("w", encoding="utf-8") as file:
                json.dump(written, file, indent=2)
                file.flush()
                os.fsync(file.fileno())
            _saved_for_good(path)
            done = path.rename(self.path / info.id)
            _saved_for_good(self.path)
        return SavedBackup(info=info, path=done, details=written)

    def delete(self, backup: SavedBackup) -> None:
        """First out of sight, so that nobody sees half a backup."""
        with _disk():
            shutil.rmtree(backup.path.rename(self.path / f"{_OLD}{backup.id}"))

    def delete_files_of_nobody(self) -> int:
        """Files that no backup needs any more. When one backup cannot be read, nobody knows what
        it needs, and then everything stays."""
        needed: set[Path] = set()
        keys = (self.keys.current, *self.keys.older)
        for backup in self.backups():
            for name, file in self.contents(backup.id).files.items():
                needed |= {self._place(self.path, key, name, file.sha256) for key in keys}
        deleted = 0
        with _disk():
            for path in list((self.path / _FILES).glob("*/*.sealed")):
                if path not in needed:
                    path.unlink()
                    deleted += 1
        return deleted


class _Careful:
    """A file whose errors say whether the disk is full."""

    def __init__(self, file: Any) -> None:
        self._file = file

    def write(self, content: bytes, /) -> int:
        with _disk():
            written: int = self._file.write(content)
            return written
