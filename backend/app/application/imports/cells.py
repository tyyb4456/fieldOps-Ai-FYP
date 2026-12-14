"""Reading the cells of one row (Doc 09 §26.6).

An empty cell says nothing, so it becomes ``KEEP``. Everything that is wrong is collected, so an
admin sees all errors of a row at once.
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, time
from enum import StrEnum

from app.application.imports.ports import RowProblem
from app.application.setup.common import KEEP, Given
from app.application.setup.people import clean_email
from app.common.exceptions import InvalidInputError
from app.domain.catalogs.rules import normalize_code
from app.domain.technicians.availability import WorkShift, check_work_hours
from app.domain.technicians.enums import Proficiency

_YES, _NO = frozenset({"yes", "true", "1"}), frozenset({"no", "false", "0"})
_DAYS = {name: day for day, name in enumerate(("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"), 1)}
_SHIFT_COLUMNS = ("work_days", "work_start", "work_end")
# Spreadsheets drop the first zero or add seconds.
_TIME = re.compile(r"([0-9]{1,2}):([0-9]{2})(:00)?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_NUMBER = re.compile(r"[0-9]{1,9}")


@dataclass(frozen=True, slots=True)
class SkillCell:
    code: str
    proficiency: Proficiency
    valid_until: date | None


class Cells:
    def __init__(self, cells: Mapping[str, str]) -> None:
        self._cells = cells
        self.problems: list[RowProblem] = []

    def problem(self, column: str | None, message: str, code: str = "INVALID_VALUE") -> None:
        self.problems.append(RowProblem(code=code, column=column, message=message))

    def _read[T](self, column: str, read: Callable[[str], T]) -> Given[T]:
        value = self._cells.get(column)
        if value is None:
            return KEEP
        try:
            return read(value)
        except InvalidInputError as error:
            self.problem(column, error.message)
            return KEEP

    # --- What finds the record. It has to be in every row. --------------------------------

    def key(self, column: str, read: Callable[[str], str] = str) -> str:
        if column not in self._cells:
            self.problem(column, "This is required in every row.", "REQUIRED")
        value = self._read(column, read)
        return "" if value is KEEP else value

    def key_code(self) -> str:
        return self.key("code", normalize_code)

    def key_email(self) -> str:
        return self.key("email", clean_email)

    # --- Values ---------------------------------------------------------------------------

    def text(self, column: str) -> Given[str | None]:
        return self._cells.get(column, KEEP)

    def email(self) -> Given[str | None]:
        return self._read("email", clean_email)

    def code(self, column: str) -> Given[str]:
        return self._read(column, normalize_code)

    def codes(self, column: str) -> Given[tuple[str, ...]]:
        return self._read(column, lambda value: _unique(normalize_code(i) for i in _items(value)))

    def flag(self, column: str) -> Given[bool]:
        return self._read(column, _flag)

    def one_of[E: StrEnum](self, column: str, choices: type[E]) -> Given[E]:
        return self._read(column, lambda value: _choice(value, choices))

    def number(self, column: str) -> Given[int | None]:
        return self._read(column, _number)

    def day(self, column: str) -> Given[date | None]:
        return self._read(column, _day)

    def skills(self) -> Given[tuple[SkillCell, ...]]:
        return self._read("skills", _skills)

    def shifts(self) -> Given[tuple[WorkShift, ...]]:
        """The same hours on each of the days."""
        missing = [name for name in _SHIFT_COLUMNS if name not in self._cells]
        if len(missing) == len(_SHIFT_COLUMNS):
            return KEEP
        for name in missing:
            self.problem(name, "Fill in work_days, work_start, and work_end together.", "REQUIRED")
        days = self._read("work_days", _weekdays)
        start, end = self._read("work_start", _time), self._read("work_end", _time)
        if days is KEEP or start is KEEP or end is KEEP:
            return KEEP
        return self._read(
            "work_end", lambda _: check_work_hours(WorkShift(day, start, end) for day in days)
        )


def _items(value: str) -> list[str]:
    return [item.strip() for item in value.split(";") if item.strip()]


def _unique[T](items: Iterable[T]) -> tuple[T, ...]:
    found = tuple(items)
    if len(set(found)) != len(found):
        raise InvalidInputError("The same entry is in this cell twice.")
    return found


def _flag(value: str) -> bool:
    if value.lower() not in _YES | _NO:
        raise InvalidInputError("Write yes or no.")
    return value.lower() in _YES


def _choice[E: StrEnum](value: str, choices: type[E]) -> E:
    try:
        return choices(value.lower())
    except ValueError:
        raise InvalidInputError(f"Write one of these: {', '.join(choices)}.") from None


def _number(value: str) -> int:
    if _NUMBER.fullmatch(value) is None:
        raise InvalidInputError("Write a whole number.")
    return int(value)


def _day(value: str) -> date:
    try:
        if _DATE.fullmatch(value) is None:
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        raise InvalidInputError("Write the date like this: 2027-06-30.") from None


def _time(value: str) -> time:
    try:
        found = _TIME.fullmatch(value)
        if found is None:
            raise ValueError
        return time(int(found[1]), int(found[2]))
    except ValueError:
        raise InvalidInputError("Write the time like this: 08:00.") from None


def _weekdays(value: str) -> tuple[int, ...]:
    items = _items(value.upper())
    if not items or not _DAYS.keys() >= set(items):
        raise InvalidInputError("Write the days like this: MON;TUE;WED;THU;FRI.")
    return _unique(_DAYS[item] for item in items)


def _skills(value: str) -> tuple[SkillCell, ...]:
    skills = tuple(_skill(item) for item in _items(value))
    _unique(skill.code for skill in skills)
    return skills


def _skill(value: str) -> SkillCell:
    parts = [part.strip() for part in value.split(":")]
    if not 2 <= len(parts) <= 3 or not all(parts):
        raise InvalidInputError(
            "Write each skill like this: HVAC:expert, or HVAC:expert:2027-06-30."
        )
    return SkillCell(
        normalize_code(parts[0]),
        _choice(parts[1], Proficiency),
        _day(parts[2]) if len(parts) == 3 else None,
    )
