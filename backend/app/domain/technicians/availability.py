"""Working hours and time off (Doc 02 §2.29, Doc 03 §4.17).

Work hours are local: 08:00 means 08:00 on the technician's own clock. They are turned into
exact moments for each date, so a change to summer time is handled.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from app.common.exceptions import InvalidInputError

MIDNIGHT = time(0)
# How far ahead the next free working time is searched.
_HORIZON_DAYS = 60
# The input that these errors are about.
_WEEK = {"field": "work_hours"}


@dataclass(frozen=True, slots=True)
class Period:
    """From ``start`` up to, but not including, ``end``. Both have a time zone."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise InvalidInputError("Times need a time zone.")
        if self.end <= self.start:
            raise InvalidInputError(
                "The end must be after the start.", details={"field": "ends_at"}
            )

    def overlaps(self, other: "Period") -> bool:
        return self.start < other.end and other.start < self.end

    def covers(self, other: "Period") -> bool:
        return self.start <= other.start and other.end <= self.end

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


@dataclass(frozen=True, slots=True, order=True)
class WorkShift:
    """One row of the weekly plan. ``end`` at 00:00 means midnight at the end of the day, so a
    night shift is two rows: 22:00 to 00:00, and 00:00 to 06:00 on the next day."""

    weekday: int  # 1 is Monday, 7 is Sunday.
    start: time
    end: time

    def __post_init__(self) -> None:
        if not 1 <= self.weekday <= 7:
            raise InvalidInputError(
                "A weekday is a number from 1 (Monday) to 7 (Sunday).", details=_WEEK
            )
        if self.start.tzinfo is not None or self.end.tzinfo is not None:
            raise InvalidInputError(
                "Work hours are local times, without a time zone.", details=_WEEK
            )
        if self.end != MIDNIGHT and self.end <= self.start:
            raise InvalidInputError("Work hours must end after they start.", details=_WEEK)


def check_work_hours(shifts: Iterable[WorkShift]) -> tuple[WorkShift, ...]:
    """Returns them in order. Split shifts are fine, overlapping ones are not."""
    ordered = tuple(sorted(shifts))
    for earlier, later in pairwise(ordered):
        if earlier.weekday == later.weekday and (
            earlier.end == MIDNIGHT or later.start < earlier.end
        ):
            raise InvalidInputError("Work hours on the same day must not overlap.", details=_WEEK)
    return ordered


def working_periods(
    shifts: Sequence[WorkShift], zone: ZoneInfo, first: date, last: date
) -> Iterator[Period]:
    """Exact working periods that start on these local dates. Touching ones are joined."""
    current: Period | None = None
    ordered = sorted(shifts)
    day = first
    while day <= last:
        for shift in ordered:
            if shift.weekday != day.isoweekday():
                continue
            end_day = day + timedelta(days=1) if shift.end == MIDNIGHT else day
            start = datetime.combine(day, shift.start, zone).astimezone(UTC)
            end = datetime.combine(end_day, shift.end, zone).astimezone(UTC)
            if end <= start:
                continue  # The whole shift falls into the hour that summer time skips.
            if current is not None and start <= current.end:
                current = Period(current.start, max(current.end, end))
                continue
            if current is not None:
                yield current
            current = Period(start, end)
        day += timedelta(days=1)
    if current is not None:
        yield current


def works_during(shifts: Sequence[WorkShift], zone: ZoneInfo, window: Period) -> bool:
    """Is the whole window inside one unbroken working period?"""
    # A week back, because joined shifts can have started days before the window.
    first = window.start.astimezone(zone).date() - timedelta(days=7)
    last = window.end.astimezone(zone).date()
    return any(period.covers(window) for period in working_periods(shifts, zone, first, last))


def is_at_work(
    shifts: Sequence[WorkShift], zone: ZoneInfo, time_off: Sequence[Period], now: datetime
) -> bool:
    """Inside the work hours, and not on time off."""
    today = now.astimezone(zone).date()
    periods = working_periods(shifts, zone, today - timedelta(days=1), today)
    return any(period.contains(now) for period in periods) and not any(
        absence.contains(now) for absence in time_off
    )


def next_free_time(
    shifts: Sequence[WorkShift], zone: ZoneInfo, time_off: Sequence[Period], now: datetime
) -> datetime | None:
    """When the technician is next at work and not on time off. ``now`` if that is already so."""
    today = now.astimezone(zone).date()
    absences = sorted(time_off, key=lambda period: period.start)
    for period in working_periods(
        shifts, zone, today - timedelta(days=7), today + timedelta(days=_HORIZON_DAYS)
    ):
        moment = max(period.start, now)
        for absence in absences:
            if absence.contains(moment):
                moment = absence.end
        if moment < period.end:
            return moment
    return None
