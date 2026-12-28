"""Deletions that somebody has asked for, written down next to the backups (ADR 0016).

A restore brings back what was deleted after the backup. What is old goes again by itself, but
nobody would know about a request: it is lost with the database. So it is written down here before
anything is deleted, and ``restore`` does it again.

    erasures/20261228T101500Z-<id>.json     one request, only with IDs and times

There is no key in it, and it needs none: without the database the IDs say nothing.
"""

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from app.domain.backups import BackupError, BackupProblem
from app.domain.retention.requests import WRITTEN_DOWN_FOR, ErasureKind

FORMAT = 1
_FOLDER = "erasures"


@dataclass(frozen=True, slots=True, kw_only=True)
class ErasureRequest:
    id: UUID
    organization_id: UUID
    kind: ErasureKind
    record_id: UUID
    requested_at: datetime


class WrittenDown:
    def __init__(self, backup_folder: Path) -> None:
        self._folder = backup_folder / _FOLDER

    def add(self, requests: Iterable[ErasureRequest]) -> None:
        """Raises ``BackupError``. After that, nothing may be deleted."""
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            for one in requests:
                path = self._folder / f"{one.requested_at.astimezone(UTC):%Y%m%dT%H%M%SZ}-{one.id}"
                unfinished = path.with_suffix(".part")
                with unfinished.open("w", encoding="utf-8") as file:
                    json.dump(
                        {
                            "format": FORMAT,
                            "id": str(one.id),
                            "organization_id": str(one.organization_id),
                            "kind": one.kind.value,
                            "record_id": str(one.record_id),
                            "requested_at": one.requested_at.isoformat(),
                        },
                        file,
                        indent=2,
                    )
                    file.flush()
                    os.fsync(file.fileno())
                unfinished.replace(path.with_suffix(".json"))
            if os.name != "nt":  # Windows cannot do it for folders.
                descriptor = os.open(self._folder, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        except OSError as error:
            raise BackupError(
                BackupProblem.FILES,
                "The request cannot be written into BACKUP_FOLDER, so a restore would not know it.",
            ) from error

    def all(self) -> list[ErasureRequest]:
        """The oldest first. Raises ``BackupError`` when one cannot be read: nobody may believe that
        everything was done again."""
        found = []
        try:
            paths = sorted(self._folder.glob("*.json")) if self._folder.is_dir() else []
            for path in paths:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if saved["format"] != FORMAT:
                    raise ValueError
                found.append(
                    ErasureRequest(
                        id=UUID(saved["id"]),
                        organization_id=UUID(saved["organization_id"]),
                        kind=ErasureKind(saved["kind"]),
                        record_id=UUID(saved["record_id"]),
                        requested_at=datetime.fromisoformat(saved["requested_at"]),
                    )
                )
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise BackupError(
                BackupProblem.FILES,
                "A request for a deletion in BACKUP_FOLDER/erasures cannot be read. Without it,"
                " somebody's data would come back.",
            ) from error
        return found

    def delete_old(self, *, now: datetime, oldest_backup: datetime | None) -> int:
        """As long as a backup has the data, the request is needed."""
        deleted = 0
        for one in self.all():
            is_needed = now - one.requested_at < WRITTEN_DOWN_FOR or (
                oldest_backup is not None and oldest_backup <= one.requested_at
            )
            if not is_needed:
                for path in self._folder.glob(f"*-{one.id}.json"):
                    path.unlink(missing_ok=True)
                    deleted += 1
        return deleted
