"""Typed access to ``organizations.settings``. A missing or unusable value means the default."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self


@dataclass(frozen=True, slots=True, kw_only=True)
class OrganizationSettings:
    # How many open jobs a technician may have. None means no limit.
    default_max_active_jobs: int | None = None

    @classmethod
    def read(cls, stored: Mapping[str, object]) -> Self:
        return cls(default_max_active_jobs=_positive(stored.get("default_max_active_jobs")))


def _positive(value: object) -> int | None:
    # ``True`` is an ``int`` in Python, but not a number of jobs.
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
