"""What is deleted by its age, and what stops the deletion (ADR 0016).

Only rules. ``app.infrastructure.retention`` counts and deletes, and
``python -m app.commands retention`` is for people.
"""

from datetime import datetime, timedelta
from enum import StrEnum

# The setting CONTENT_RETENTION_MONTHS: files, chats, and everything that was typed.
CONTENT_MONTHS = 24
# The same number is in a trigger of the database (migration 0036).
AUDIT_MONTHS = 36
LEAVE_MONTHS = 12
# Our own records: events, repeated requests, solved failures.
TECHNICAL_DAYS = 30
# Nobody loses a chat in which they have just written, however old the complaint is.
SILENT_DAYS = 30
# Of a file that no row knows. Its row can come some seconds later, and never days later.
FILE_DAYS = 7
HALF_FILE_HOURS = 24


class Kind(StrEnum):
    """In this order. The quick ones first, so that they always get their turn."""

    EVENTS = "events"
    REPEATS = "repeated_requests"
    FAILURES = "solved_failures"
    REASONS = "typed_reasons"
    LEAVE = "leave"
    AUDIT = "audit"
    FILES = "files_without_a_row"
    CHATS = "chats"
    COMPLAINTS = "complaints"

    @property
    def words(self) -> str:
        return _WORDS[self]


_WORDS = {
    Kind.EVENTS: "events that were sent, with their receipts",
    Kind.REPEATS: "records against a repeated request",
    Kind.FAILURES: "failed tasks that were solved",
    Kind.REASONS: "typed reasons of audit entries",
    Kind.LEAVE: "leave and sick leave of technicians",
    Kind.AUDIT: "audit entries",
    Kind.FILES: "files that no row knows",
    Kind.CHATS: "chats",
    Kind.COMPLAINTS: "complaints whose words and files are deleted",
}


class Stop(StrEnum):
    """Why nothing is deleted, although it is switched on. A person decides."""

    CLOCKS_DIFFER = "clocks_differ"
    LONG_SILENCE = "long_silence"
    MUCH_MORE = "much_more"

    @property
    def words(self) -> str:
        return _WHY[self]


_WHY = {
    Stop.CLOCKS_DIFFER: "the clocks of the worker and of the database differ",
    Stop.LONG_SILENCE: "the last run was too long ago, so the clock may be wrong",
    Stop.MUCH_MORE: "much more is due than on other days",
}

CLOCKS_MAY_DIFFER = timedelta(minutes=5)
# It runs every hour. A clock that jumps by a year looks as if nothing had run for a year.
LONGEST_SILENCE = timedelta(hours=48)
# So many are never "much more".
FEW = 500
TIMES_MORE = 10
# The number of today is compared with the largest one of so many days.
DAYS_COMPARED = 14
DAYS_KEPT = 30


def problem_of_the_clock(*, database: datetime, ours: datetime, last_run: datetime) -> Stop | None:
    if abs(database - ours) > CLOCKS_MAY_DIFFER:
        return Stop.CLOCKS_DIFFER
    if abs(database - last_run) > LONGEST_SILENCE:
        return Stop.LONG_SILENCE
    return None


def is_much_more(due: int, *, usual: int | None) -> bool:
    """``usual``: the largest number of the last days that nobody had to look at."""
    return due > max(FEW, TIMES_MORE * (usual or 0))


def is_nearly(seen: int, now: int) -> bool:
    """Every minute something gets old, so the number that a person has read a moment ago is not
    exactly the one of now."""
    return abs(seen - now) <= max(10, seen // 100)


def most_files_without_a_row(expected: int) -> int:
    """With more than this, the folder probably belongs to another database."""
    return 0 if expected == 0 else min(100, max(5, expected // 100))
