"""Files that no row knows, and files that were only half written (ADR 0016).

Imports and documents save the file before its row. When the database goes away in between, the file
stays, and nobody ever finds it. But the same thing is seen when this folder belongs to another
database, and then every file has no row. So a few of them go, and many of them stop the deletion.
"""

import time
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app.application.files import FileStorage
from app.domain.retention.rules import (
    FILE_DAYS,
    HALF_FILE_HOURS,
    most_files_without_a_row,
)
from app.infrastructure.storage.inventory import PLACES, expected_files, files_in, half_written

_DAY_NS = 24 * 3600 * 1_000_000_000


@dataclass(frozen=True, slots=True)
class FilesWithoutARow:
    session_factory: sessionmaker[Session]
    storage: FileStorage
    folder: Path

    def _found(self) -> tuple[list[str], list[Path], int]:
        """The files of nobody, the half ones, and how many files the database expects."""
        # First the folder and then the database. The other way round, a file whose row comes in
        # between would look like a file of nobody.
        there = files_in(self.folder)
        halves = half_written(self.folder, older_than_s=HALF_FILE_HOURS * 3600)
        with self.session_factory() as session:
            expected = expected_files(session.connection())
        old = time.time_ns() - FILE_DAYS * _DAY_NS
        nobodys = [
            key
            for key, (_, at_ns) in there.items()
            # What is not ours was put there by somebody, and is left alone.
            if key not in expected and at_ns < old and key.split("/")[0] in PLACES
        ]
        needed = sum(file.is_needed for file in expected.values())
        return sorted(nobodys), halves, needed

    def look(self) -> tuple[int, int]:
        """How many there are, and from how many on somebody has to look at it."""
        nobodys, halves, expected = self._found()
        return len(nobodys) + len(halves), most_files_without_a_row(expected)

    def delete(self) -> int:
        """Asks the database again, right before."""
        nobodys, halves, _ = self._found()
        for path in halves:
            path.unlink(missing_ok=True)
        self._delete(nobodys)
        return len(nobodys) + len(halves)

    def _delete(self, keys: Collection[str]) -> None:
        for key in keys:
            self.storage.delete(key)
