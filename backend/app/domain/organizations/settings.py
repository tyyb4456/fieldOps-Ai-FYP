"""Typed access to ``organizations.settings``. A missing or unusable value means the default."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

_REOPEN_WINDOW_DAYS = 14
_CONFIRMATION_DAYS = 7
_CONFIRMATION_REMINDER_DAYS = 3


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSettings:
    # How many open jobs a technician may have. None means no limit.
    default_max_active_jobs: int | None = None
    # How long a customer can reopen a completed complaint.
    reopen_window_days: int = _REOPEN_WINDOW_DAYS
    # How long a customer can say whether the work fixed the problem.
    confirmation_days: int = _CONFIRMATION_DAYS
    # After so many days without an answer they are reminded once.
    confirmation_reminder_days: int = _CONFIRMATION_REMINDER_DAYS

    @classmethod
    def read(cls, stored: Mapping[str, object]) -> Self:
        return cls(
            default_max_active_jobs=_positive(stored.get("default_max_active_jobs")),
            reopen_window_days=_positive(stored.get("reopen_window_days")) or _REOPEN_WINDOW_DAYS,
            confirmation_days=_positive(stored.get("confirmation_days")) or _CONFIRMATION_DAYS,
            confirmation_reminder_days=_positive(stored.get("confirmation_reminder_days"))
            or _CONFIRMATION_REMINDER_DAYS,
        )


def _positive(value: object) -> int | None:
    # ``True`` is an ``int`` in Python, but not a number of jobs.
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
