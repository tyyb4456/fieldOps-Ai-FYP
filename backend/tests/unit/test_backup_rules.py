"""When a backup is due, and which ones stay (ADR 0016)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.backups import (
    AGAIN_AFTER,
    BackupError,
    BackupInfo,
    BackupKind,
    BackupProblem,
    is_due,
    should_try_restore,
    to_delete,
)

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
SECOND, HOUR, DAY = timedelta(seconds=1), timedelta(hours=1), timedelta(days=1)
EVERY = 4 * HOUR


def _backup(age: timedelta, kind: BackupKind = BackupKind.REGULAR) -> BackupInfo:
    return BackupInfo(id=f"{age}{kind}", kind=kind, data_until=NOW - age)


def _left(backups: list[BackupInfo], now: datetime = NOW) -> list[timedelta]:
    gone = to_delete(backups, now=now, keep_days=30)
    return [NOW - one.data_until for one in backups if one.id not in gone]


def test_one_is_due_after_four_hours_and_soon_after_a_failure() -> None:
    assert is_due(None, None, every=EVERY, now=NOW)
    assert not is_due(NOW - EVERY + SECOND, None, every=EVERY, now=NOW)
    assert is_due(NOW - EVERY, None, every=EVERY, now=NOW)
    # A failure does not make it wait for four hours, and does not make it try all the time.
    assert not is_due(NOW - EVERY, NOW - AGAIN_AFTER + SECOND, every=EVERY, now=NOW)
    assert is_due(NOW - EVERY, NOW - AGAIN_AFTER, every=EVERY, now=NOW)


def test_one_each_day_is_restored_and_each_one_before_a_release() -> None:
    assert should_try_restore(BackupKind.REGULAR, None, now=NOW)
    assert should_try_restore(BackupKind.REGULAR, NOW - DAY, now=NOW)
    assert not should_try_restore(BackupKind.REGULAR, NOW - DAY + SECOND, now=NOW)
    assert should_try_restore(BackupKind.RELEASE, NOW, now=NOW)


def test_all_of_three_days_stay_and_then_the_last_of_each_day() -> None:
    # Every four hours for 40 days: 00:00, 04:00, 08:00, 12:00, 16:00 and 20:00.
    backups = [_backup(number * EVERY) for number in range(40 * 6)]
    left = _left(backups)

    young = [age for age in left if age < 3 * DAY]
    assert young == [number * EVERY for number in range(18)]
    old = [NOW - age for age in left if age >= 3 * DAY]
    assert {moment.hour for moment in old} == {20}
    assert len({moment.date() for moment in old}) == len(old) == 27
    assert max(left) < 30 * DAY


def test_one_before_a_release_stays_for_all_the_time() -> None:
    release = _backup(10 * DAY + 3 * HOUR, BackupKind.RELEASE)
    later = [_backup(10 * DAY - number * HOUR) for number in range(1, 5)]
    young = [_backup(number * HOUR) for number in range(3)]

    assert 10 * DAY + 3 * HOUR in _left([release, *later, *young])
    very_old = _backup(31 * DAY, BackupKind.RELEASE)
    assert 31 * DAY not in _left([very_old, *young])


@pytest.mark.parametrize("now", [NOW, NOW + 400 * DAY, NOW + 40 * 365 * DAY])
def test_the_newest_three_stay_whatever_the_clock_says(now: datetime) -> None:
    backups = [_backup(number * DAY) for number in range(10)]

    assert _left(backups, now)[:3] == [0 * DAY, 1 * DAY, 2 * DAY]
    assert _left(backups[:2], now) == [0 * DAY, 1 * DAY]


def test_the_oldest_go_first() -> None:
    backups = [_backup(number * DAY) for number in (50, 40, 60, 0, 1, 2)]

    gone = to_delete(backups, now=NOW, keep_days=30)
    assert gone == tuple(_backup(number * DAY).id for number in (60, 50, 40))


def test_every_problem_has_words_and_its_number_never_changes() -> None:
    assert all(problem.words for problem in BackupProblem)
    assert str(BackupError(BackupProblem.DISK_FULL)) == "There is not enough space on the disk."
    # They are saved in the database.
    assert {problem.name: problem.value for problem in BackupProblem} == {
        "UNEXPECTED": 1,
        "DATABASE_AWAY": 2,
        "TOOLS": 3,
        "DISK_FULL": 4,
        "FILES": 5,
        "KEY": 6,
        "DAMAGED": 7,
        "CANNOT_BE_RESTORED": 8,
    }
