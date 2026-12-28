"""Rules of the backups (ADR 0016): when one is due, which ones stay, and what can go wrong.

Only rules. ``app.infrastructure.backup`` makes the backups and brings them back, and
``guides/restore-a-backup.md`` says what a person does.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum, StrEnum

# At most 6 hours may be lost. So there is time to try again when one does not work.
MOST_HOURS_BETWEEN = 4
# After one that did not work.
AGAIN_AFTER = timedelta(minutes=15)
# So often a backup is really restored, into a database that is deleted afterwards.
TRY_RESTORE_EVERY = timedelta(days=1)
# A release may only change the database when there is a backup that is younger.
FRESH_FOR_A_RELEASE = timedelta(hours=1)

# Every backup of these days stays, and after that the last one of each day.
ALL_OF_DAYS = 3
# They stay however old they are. Otherwise a wrong clock, or weeks without a good backup, would
# delete everything that is left.
NEWEST_STAY = 3


class BackupKind(StrEnum):
    REGULAR = "regular"
    # Right before a release changes the database.
    RELEASE = "release"


class BackupProblem(IntEnum):
    """Why there is no new backup. The numbers are saved, so they never change."""

    UNEXPECTED = 1
    DATABASE_AWAY = 2
    TOOLS = 3
    DISK_FULL = 4
    FILES = 5
    KEY = 6
    DAMAGED = 7
    CANNOT_BE_RESTORED = 8

    @property
    def words(self) -> str:
        return _WORDS[self]


_WORDS = {
    BackupProblem.UNEXPECTED: "an error that nobody has expected",
    BackupProblem.DATABASE_AWAY: "the database cannot be reached",
    BackupProblem.TOOLS: "pg_dump or pg_restore does not work, or has another version",
    BackupProblem.DISK_FULL: "there is not enough space on the disk",
    BackupProblem.FILES: "the folder of the backups or of the files cannot be used",
    BackupProblem.KEY: "the key is missing or wrong",
    BackupProblem.DAMAGED: "what was written could not be read again",
    BackupProblem.CANNOT_BE_RESTORED: "it could not be restored in a test",
}


class BackupError(Exception):
    """``text`` is for the person at the command: it never holds data of the database."""

    def __init__(self, problem: BackupProblem, text: str | None = None) -> None:
        self.problem = problem
        self.text = text or f"{problem.words[0].upper()}{problem.words[1:]}."
        super().__init__(self.text)


@dataclass(frozen=True, slots=True, kw_only=True)
class BackupInfo:
    """One that was checked. What was not checked is no backup."""

    id: str
    kind: BackupKind
    # Everything that was saved until then is in it.
    data_until: datetime
    # It was really restored once.
    was_restored: bool = False


def is_due(
    newest: datetime | None, last_failure: datetime | None, *, every: timedelta, now: datetime
) -> bool:
    if last_failure is not None and now - last_failure < AGAIN_AFTER:
        return False
    return newest is None or now - newest >= every


def should_try_restore(kind: BackupKind, last_tried: datetime | None, *, now: datetime) -> bool:
    if kind is BackupKind.RELEASE or last_tried is None:
        return True
    return now - last_tried >= TRY_RESTORE_EVERY


def to_delete(backups: Sequence[BackupInfo], *, now: datetime, keep_days: int) -> tuple[str, ...]:
    """The oldest first."""
    newest_first = sorted(backups, key=lambda one: one.data_until, reverse=True)
    last_of_a_day: set[object] = set()
    old = []
    for place, backup in enumerate(newest_first):
        age = now - backup.data_until
        day = backup.data_until.date()
        is_last_of_its_day = day not in last_of_a_day
        last_of_a_day.add(day)
        if place < NEWEST_STAY:
            continue
        stays = age < timedelta(days=ALL_OF_DAYS) or (
            age < timedelta(days=keep_days)
            and (is_last_of_its_day or backup.kind is BackupKind.RELEASE)
        )
        if not stays:
            old.append(backup.id)
    return tuple(reversed(old))
