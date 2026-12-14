"""Reading and writing CSV files, what their rows mean, and where uploads are kept."""

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.middleware.body_limit import MAX_BODY_BYTES
from app.application.files import FileMissingError
from app.application.imports.cells import Cells, SkillCell
from app.application.imports.rows import column_names, example_row, read_rows, required_columns
from app.application.imports.table import read_table, write_table
from app.application.setup.common import KEEP
from app.common.exceptions import (
    FileTooLargeError,
    ImportFileInvalidError,
    ServiceUnavailableError,
)
from app.config import AppEnv, Settings
from app.domain.setup.imports import (
    MAX_FILE_BYTES,
    MAX_ROWS,
    ImportAction,
    ImportStatus,
    ImportType,
    import_actions,
    import_state,
)
from app.domain.technicians.availability import WorkShift
from app.domain.technicians.enums import Proficiency
from app.infrastructure.storage.local import LocalFileStorage
from app.main import create_app

COLUMNS = ("code", "name", "active")


def _read(text: str | bytes) -> list[dict[str, str]]:
    content = text.encode() if isinstance(text, str) else text
    rows = read_table(content, columns=COLUMNS, required={"code", "name"})
    return [dict(row.cells) for row in rows]


# --- The table ----------------------------------------------------------------------------


def test_a_file_as_excel_and_others_write_it() -> None:
    expected = [{"code": "A", "name": "Größe, big"}]

    assert _read('code,name\nA,"Größe, big"\n') == expected
    assert _read('\ufeffcode,name\r\nA,"Größe, big"\r\n') == expected
    assert _read(' Name , CODE ,,\n"Größe, big", A ,,\n,,,\n') == expected


def test_the_number_of_a_row_is_the_one_of_the_spreadsheet() -> None:
    rows = read_table(
        b'code,name\nA,"two\nlines"\n\nB,x,,too much\n', columns=COLUMNS, required={"code"}
    )

    assert [(row.number, row.has_too_many_cells) for row in rows] == [(2, False), (4, True)]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("code,name\nGröße,x".encode("latin-1"), "encoding"),
        ("code,name\nA,x".encode("utf-16"), "encoding"),
        (b"PK\x03\x04\x00\x00", "encoding"),
        (b"code;name\nA;x", "delimiter"),
        (b"code\tname\nA\tx", "delimiter"),
        (b"code,name,organization_id\nA,x,1", "header"),
        (b"code,name,code\nA,x,B", "header"),
        (b"code\nA", "header"),
        (b"", "empty"),
        (b"code,name\n,\n", "empty"),
        (b'code,name\nA,"x', "format"),
    ],
)
def test_what_is_wrong_with_the_whole_file(content: bytes, reason: str) -> None:
    with pytest.raises(ImportFileInvalidError) as error:
        _read(content)
    assert error.value.details["reason"] == reason


def test_the_limits() -> None:
    rows = "".join(f"C{number},x\n" for number in range(MAX_ROWS))
    assert len(_read("code,name\n" + rows)) == MAX_ROWS
    with pytest.raises(ImportFileInvalidError) as error:
        _read("code,name\n" + rows + "one,more")
    assert error.value.details["reason"] == "too_many_rows"
    with pytest.raises(FileTooLargeError):
        _read(b"x" * (MAX_FILE_BYTES + 1))


@pytest.mark.parametrize("text", ["=1+1", "+49 30 1", "-5", "@SUM(A1)"])
def test_a_formula_is_protected_and_comes_back_as_it_was(text: str) -> None:
    content = write_table(COLUMNS, [{"code": "A", "name": text}])

    assert f",'{text}," in content.decode("utf-8-sig")
    assert _read(content) == [{"code": "A", "name": text}]


# --- The cells ----------------------------------------------------------------------------


def test_cells_become_values() -> None:
    cells = Cells(
        {
            "active": "YES",
            "day": "2027-06-30",
            "number": "3",
            "regions": "north; south",
            "skills": "hvac:Expert; ELEC:qualified:2027-06-30",
            "work_days": "mon;tue",
            "work_start": "8:00",
            "work_end": "17:00:00",
        }
    )

    assert cells.flag("active") is True
    assert cells.day("day") == date(2027, 6, 30)
    assert cells.number("number") == 3
    assert cells.codes("regions") == ("NORTH", "SOUTH")
    assert cells.skills() == (
        SkillCell("HVAC", Proficiency.EXPERT, None),
        SkillCell("ELEC", Proficiency.QUALIFIED, date(2027, 6, 30)),
    )
    assert cells.shifts() == (
        WorkShift(1, time(8), time(17)),
        WorkShift(2, time(8), time(17)),
    )
    assert cells.text("missing") is KEEP
    assert cells.flag("missing") is KEEP
    assert cells.problems == []


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("active", "maybe"),
        ("install_date", "31/05/2024"),
        ("install_date", "2024-02-31"),
        ("max_active_jobs", "three"),
        ("regions", "NORTH;north"),
        ("skills", "HVAC"),
        ("skills", "HVAC:master"),
        ("skills", "HVAC:expert;HVAC:basic"),
        ("email", "nobody"),
    ],
)
def test_a_wrong_cell_is_named(column: str, value: str) -> None:
    cells = Cells({column: value})
    cells.flag("active")
    cells.day("install_date")
    cells.number("max_active_jobs")
    cells.codes("regions")
    cells.skills()
    cells.email()

    assert [problem.column for problem in cells.problems] == [column]


def test_work_hours_belong_together() -> None:
    cells = Cells({"work_days": "MON", "work_start": "08:00"})

    assert cells.shifts() is KEEP
    assert [(one.code, one.column) for one in cells.problems] == [("REQUIRED", "work_end")]


# --- The rows -----------------------------------------------------------------------------


def _problems(kind: ImportType, *rows: str) -> list[tuple[int, str]]:
    table = read_table(
        "\n".join(rows).encode(), columns=column_names(kind), required=required_columns(kind)
    )
    return [(row.number, one.code) for row in read_rows(kind, table) for one in row.errors]


@pytest.mark.parametrize("kind", list(ImportType))
def test_the_example_of_a_template_is_right_except_that_it_is_the_example(
    kind: ImportType,
) -> None:
    template = write_table(column_names(kind), [example_row(kind)]).decode()

    assert _problems(kind, template) == [(2, "EXAMPLE_ROW")]


def test_rows_that_do_not_fit_together() -> None:
    assert _problems(ImportType.SKILLS, "code,name", "ab,One", "AB,Two") == [(3, "DUPLICATE_ROW")]
    # One person who looks after two customers.
    contacts = "account_ref,name,email"
    same = _problems(ImportType.CONTACTS, contacts, "C1,Lee,a@x.test", "C2,Lee,A@x.test")
    assert same == []
    other = _problems(ImportType.CONTACTS, contacts, "C1,Lee,a@x.test", "C2,Kim,a@x.test")
    assert other == [(3, "DIFFERENT_PERSON")]


# --- The steps ----------------------------------------------------------------------------


def test_an_import_expires_at_its_time() -> None:
    now = datetime.now(UTC)
    later = now + timedelta(seconds=1)

    assert import_state(ImportStatus.VALIDATED, later, now=now) is ImportStatus.VALIDATED
    assert import_state(ImportStatus.VALIDATED, now, now=now) is ImportStatus.EXPIRED
    assert import_state(ImportStatus.COMPLETED, now, now=now) is ImportStatus.COMPLETED


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (ImportStatus.UPLOADED, {ImportAction.CANCEL}),
        (ImportStatus.VALIDATING, {ImportAction.CANCEL}),
        (ImportStatus.VALIDATED, set(ImportAction)),
        (ImportStatus.COMMITTING, set()),
        (ImportStatus.COMPLETED_WITH_ERRORS, {ImportAction.DOWNLOAD_ERRORS}),
        (ImportStatus.EXPIRED, {ImportAction.DOWNLOAD_ERRORS}),
    ],
)
def test_what_can_be_done(state: ImportStatus, expected: set[ImportAction]) -> None:
    assert set(import_actions(state, changes=1, errors=1, purged=False)) == expected


def test_nothing_to_apply_and_nothing_to_download() -> None:
    def actions(changes: int, errors: int, *, purged: bool = False) -> tuple[ImportAction, ...]:
        return import_actions(ImportStatus.VALIDATED, changes=changes, errors=errors, purged=purged)

    assert actions(0, 0) == (ImportAction.CANCEL,)
    assert ImportAction.DOWNLOAD_ERRORS not in actions(1, 1, purged=True)


# --- The storage --------------------------------------------------------------------------


def test_a_file_is_saved_read_and_deleted(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path / "files")
    storage.save("imports/one/a.csv", b"content")

    assert storage.read("imports/one/a.csv") == b"content"
    assert [path.name for path in (tmp_path / "files/imports/one").iterdir()] == ["a.csv"]
    storage.delete("imports/one/a.csv")
    storage.delete("imports/one/a.csv")
    with pytest.raises(FileMissingError):
        storage.read("imports/one/a.csv")


@pytest.mark.parametrize("key", ["../a.csv", "/a.csv", "a/../b.csv", "C:/a.csv", "a\\b.csv", ""])
def test_a_key_never_leaves_the_folder(tmp_path: Path, key: str) -> None:
    storage = LocalFileStorage(tmp_path)
    for use in (storage.read, storage.delete, lambda one: storage.save(one, b"x")):
        with pytest.raises(ValueError, match="not a key"):
            use(key)


def test_a_folder_that_cannot_be_used_is_a_problem_of_the_service(tmp_path: Path) -> None:
    in_the_way = tmp_path / "file"
    in_the_way.write_text("not a folder")

    with pytest.raises(ServiceUnavailableError):
        LocalFileStorage(in_the_way).save("a.csv", b"x")


# --- The size of a request ----------------------------------------------------------------


def test_a_large_request_is_refused_before_anybody_signs_in() -> None:
    piece = b"x" * 1024 * 1024
    pieces = MAX_BODY_BYTES // len(piece) + 1
    form = {"Content-Type": "multipart/form-data; boundary=b"}
    with TestClient(create_app(Settings(app_env=AppEnv.TEST, _env_file=None))) as client:
        announced = client.post("/api/v1/admin/imports", content=piece * pieces, headers=form)
        streamed = client.post(
            "/api/v1/admin/imports", content=(piece for _ in range(pieces)), headers=form
        )

    for response in (announced, streamed):
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
        assert response.json()["error"]["request_id"]
