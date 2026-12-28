"""How often one person may do something (ADR 0016, Doc 11 §10.5).

Two kinds. The limits below are counted in Redis, and without Redis the app goes on without them.
The older ones (messages, files, documents, imports, invitations) are counted in the database,
from what was saved, and use only ``check_hourly``.
"""

import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from app.common.exceptions import RateLimitedError

_HOUR = timedelta(hours=1)
_SECONDS_UP_TO = 90


class Limited(StrEnum):
    """The value is a part of the key in Redis."""

    REQUESTS = "requests"
    # On the Knowledge page and by the assistant, together. The investigation does not count.
    SEARCHES = "searches"
    COMPLAINTS = "complaints"
    NOTES = "notes"
    # Cancelling and reopening, together: so nobody can go back and forth for ever.
    CANCELLATIONS = "cancellations"


_TOO_MANY = {
    Limited.REQUESTS: "Too many requests in a short time.",
    Limited.SEARCHES: "Too many searches in one minute.",
    Limited.COMPLAINTS: "Too many new complaints in one hour.",
    Limited.NOTES: "Too many notes in one hour.",
    Limited.CANCELLATIONS: "Too many cancellations and reopenings in one hour.",
}


class Limits(Protocol):
    def take(self, what: Limited, person: UUID | str | None) -> None:
        """Counts one, or raises ``RateLimitedError``. A refused one does not count, and neither
        does our own work, which has no person.

        In a transaction call it last, just before the commit: what fails for another reason
        should not count.
        """
        ...


class NoLimits:
    """For commands, workers and tests."""

    def take(self, what: Limited, person: UUID | str | None) -> None:
        return None


def _in(seconds: int) -> str:
    if seconds <= _SECONDS_UP_TO:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    return f"{math.ceil(seconds / 60)} minutes"


def too_many(message: str, *, retry_after: float | None, remaining: int = 0) -> RateLimitedError:
    """``retry_after`` in seconds. None: waiting does not help."""
    details: dict[str, object] = {"remaining": remaining}
    if retry_after is None:
        return RateLimitedError(message, details=details)
    seconds = max(math.ceil(retry_after), 1)
    details["retry_after_seconds"] = seconds
    return RateLimitedError(f"{message} Try again in {_in(seconds)}.", details=details)


def limit_reached(what: Limited, *, retry_after: float) -> RateLimitedError:
    return too_many(_TOO_MANY[what], retry_after=retry_after)


def check_hourly(
    times: Sequence[datetime], per_hour: int, message: str, *, now: datetime, wanted: int = 1
) -> None:
    """``times``: of everything in the last hour, in any order."""
    too_much = len(times) + wanted - per_hour
    if too_much <= 0:
        return
    # So many of the oldest must be over first.
    retry_after = (
        None
        if too_much > len(times)
        # Something can be newer than ``now``, when this had to wait for somebody else.
        else min(sorted(times)[too_much - 1] + _HOUR - now, _HOUR).total_seconds()
    )
    raise too_many(message, retry_after=retry_after, remaining=max(per_hour - len(times), 0))
