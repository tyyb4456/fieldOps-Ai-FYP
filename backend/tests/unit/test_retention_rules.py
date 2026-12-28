"""What stops the deletion, and the list next to the backups (ADR 0016)."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.config import Settings
from app.domain.backups import BackupError
from app.domain.organizations.rules import looks_like_email, normalize_email
from app.domain.retention.requests import (
    WRITTEN_DOWN_FOR,
    ErasureKind,
    nameless,
    no_address,
    no_reference,
)
from app.domain.retention.rules import (
    Kind,
    Stop,
    is_much_more,
    is_nearly,
    most_files_without_a_row,
    problem_of_the_clock,
)
from app.infrastructure.backup.written_down import ErasureRequest, WrittenDown

NOW = datetime(2029, 1, 1, tzinfo=UTC)
SECOND, HOUR, DAY = timedelta(seconds=1), timedelta(hours=1), timedelta(days=1)


@pytest.mark.parametrize(
    ("ours", "last_run", "why"),
    [
        (NOW, NOW - HOUR, None),
        (NOW + 5 * 60 * SECOND, NOW - 48 * HOUR, None),
        (NOW + 301 * SECOND, NOW, Stop.CLOCKS_DIFFER),
        (NOW - 301 * SECOND, NOW, Stop.CLOCKS_DIFFER),
        (NOW, NOW - 48 * HOUR - SECOND, Stop.LONG_SILENCE),
        # Both clocks were a year ahead, and are right again.
        (NOW, NOW + 365 * DAY, Stop.LONG_SILENCE),
    ],
)
def test_a_wrong_clock(ours: datetime, last_run: datetime, why: Stop | None) -> None:
    assert problem_of_the_clock(database=NOW, ours=ours, last_run=last_run) is why


@pytest.mark.parametrize(
    ("due", "usual", "stops"),
    [
        (500, None, False),
        (501, None, True),
        (500, 1, False),
        (501, 50, True),
        (510, 51, False),
        (10_000, 1000, False),
        (10_001, 1000, True),
    ],
)
def test_much_more_than_usual(due: int, usual: int | None, stops: bool) -> None:
    assert is_much_more(due, usual=usual) is stops


@pytest.mark.parametrize(
    ("seen", "now", "is_enough"),
    [
        (0, 0, True),
        (0, 10, True),
        (0, 11, False),
        (5000, 5050, True),
        (5000, 5051, False),
        (5000, 4949, False),
        (12, 1_200_000, False),
    ],
)
def test_the_number_that_a_person_has_read(seen: int, now: int, is_enough: bool) -> None:
    assert is_nearly(seen, now) is is_enough


@pytest.mark.parametrize(
    ("expected", "most"), [(0, 0), (1, 5), (500, 5), (600, 6), (10_000, 100), (1_000_000, 100)]
)
def test_from_how_many_files_on_somebody_looks(expected: int, most: int) -> None:
    assert most_files_without_a_row(expected) == most


def test_a_typing_mistake_cannot_delete_everything() -> None:
    assert Settings(_env_file=None).content_retention_months == 24
    for months in (0, 2, 11, 121):
        with pytest.raises(ValueError, match="content_retention_months"):
            Settings(content_retention_months=months, _env_file=None)


def test_every_kind_has_words() -> None:
    assert all(one.words for one in (*Kind, *Stop))


def test_who_was_deleted_has_no_name_and_no_real_address() -> None:
    first, second = uuid4(), uuid4()
    assert nameless(ErasureKind.PERSON, first) != nameless(ErasureKind.PERSON, second)
    address = no_address(first)
    # As the rules of the table want it, and nobody can ever own it (RFC 2606).
    assert looks_like_email(address) and normalize_email(address) == address
    assert address.endswith(".invalid")
    assert no_reference(first) != no_reference(second)


# --- The list -----------------------------------------------------------------------------


def _request(ago: timedelta = timedelta(0)) -> ErasureRequest:
    return ErasureRequest(
        id=uuid4(),
        organization_id=uuid4(),
        kind=ErasureKind.PERSON,
        record_id=uuid4(),
        requested_at=NOW - ago,
    )


def test_a_request_is_written_down_only_with_ids(tmp_path: Path) -> None:
    listed = WrittenDown(tmp_path)
    assert listed.all() == []
    first, second = _request(DAY), _request()
    listed.add([second])
    listed.add([first])
    assert listed.all() == [first, second]
    for path in (tmp_path / "erasures").iterdir():
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert set(saved) == {
            "format", "id", "organization_id", "kind", "record_id", "requested_at",
        }  # fmt: skip
        assert UUID(saved["record_id"])


@pytest.mark.parametrize("content", ["", "{}", '{"format": 2}', "[1]"])
def test_a_list_that_cannot_be_read_stops_everything(tmp_path: Path, content: str) -> None:
    listed = WrittenDown(tmp_path)
    listed.add([_request()])
    (tmp_path / "erasures" / "20290101T000000Z-x.json").write_text(content, encoding="utf-8")
    with pytest.raises(BackupError, match="cannot be read"):
        listed.all()


def test_when_it_cannot_be_written_nothing_may_be_deleted(tmp_path: Path) -> None:
    (tmp_path / "erasures").write_text("this is a file", encoding="utf-8")
    with pytest.raises(BackupError, match="would not know it"):
        WrittenDown(tmp_path).add([_request()])


def test_it_stays_as_long_as_a_backup_has_the_data(tmp_path: Path) -> None:
    listed = WrittenDown(tmp_path)
    young, old = _request(WRITTEN_DOWN_FOR - HOUR), _request(WRITTEN_DOWN_FOR + HOUR)
    listed.add([young, old])
    # The backups have not worked for a long time, so the last one is older.
    assert listed.delete_old(now=NOW, oldest_backup=old.requested_at - HOUR) == 0
    assert listed.delete_old(now=NOW, oldest_backup=NOW - 30 * DAY) == 1
    assert listed.all() == [young]
    assert listed.delete_old(now=NOW + DAY, oldest_backup=None) == 1
