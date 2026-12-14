"""Reading and writing CSV text (Doc 09 §26.6, Doc 11 §9.3).

This part only knows rows and columns. What a cell means is in ``rows.py``. No cell is ever run
as a formula or put into a query.
"""

import csv
import io
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from app.common.exceptions import FileTooLargeError, ImportFileInvalidError
from app.domain.setup.imports import MAX_FILE_BYTES, MAX_ROWS

# The errors file has these two more, and it can be uploaded again after it was corrected.
ERROR_COLUMNS = ("error_code", "error_message")
_BOM = "﻿"
# A spreadsheet takes a cell that starts like this for a formula.
_FORMULA = ("=", "+", "-", "@", "\t", "\r")
SAVE_AS = 'In Excel, save it as "CSV UTF-8 (Comma delimited)".'


@dataclass(frozen=True, slots=True, kw_only=True)
class TableRow:
    # As a spreadsheet shows it: the header is row 1.
    number: int
    # Only the cells with something in them.
    cells: Mapping[str, str]
    # More cells than the header has columns.
    has_too_many_cells: bool = False


def _refuse(reason: str, message: str) -> ImportFileInvalidError:
    return ImportFileInvalidError(message, details={"reason": reason})


def read_table(
    content: bytes, *, columns: Sequence[str], required: Collection[str]
) -> Sequence[TableRow]:
    """Every row that is not empty. Raises ``ImportFileInvalidError`` for the file as a whole."""
    if len(content) > MAX_FILE_BYTES:
        raise FileTooLargeError(
            f"This file is too large. Use at most {MAX_FILE_BYTES // 1024 // 1024} MB."
        )
    reader = csv.reader(io.StringIO(_decode(content), newline=""), strict=True)
    rows: list[TableRow] = []
    header: Sequence[str] | None = None
    number = 0
    try:
        for number, found in enumerate(reader, start=1):
            cells = [_clean(cell) for cell in found]
            if header is None:
                header = _check_header(cells, columns=columns, required=required)
                continue
            if not any(cells):
                continue
            if len(rows) == MAX_ROWS:
                raise _refuse(
                    "too_many_rows",
                    f"This file has too many rows. Use at most {MAX_ROWS} in one file.",
                )
            rows.append(
                TableRow(
                    number=number,
                    cells={
                        name: cell
                        for name, cell in zip(header, cells, strict=False)
                        if cell and name not in ERROR_COLUMNS
                    },
                    has_too_many_cells=any(cells[len(header) :]),
                )
            )
    except csv.Error:
        raise _refuse(
            "format",
            f"Row {number + 1} cannot be read. Look for a quotation mark that is not closed.",
        ) from None
    if not rows:
        raise _refuse("empty", "This file has no rows below the header.")
    return rows


def _decode(content: bytes) -> str:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = "\x00"
    if "\x00" in text:
        raise _refuse("encoding", f"This is not a CSV file in UTF-8. {SAVE_AS}")
    return text


def _clean(cell: str) -> str:
    cell = cell.strip()
    # Put there by ``_protect``, so that a corrected errors file has the same values again.
    if cell.startswith("'") and cell[1:].startswith(_FORMULA):
        return cell[1:].strip()
    return cell


def _check_header(
    cells: Sequence[str], *, columns: Sequence[str], required: Collection[str]
) -> Sequence[str]:
    """The order does not matter, and optional columns can be left out."""
    names = [cell.lower() for cell in cells]
    while names and not names[-1]:
        # A spreadsheet can add empty columns at the end.
        names.pop()
    if len(names) == 1 and any(sign in names[0] for sign in ";\t"):
        raise _refuse(
            "delimiter", f"The columns of this file are not separated by commas. {SAVE_AS}"
        )
    known = {*columns, *ERROR_COLUMNS}
    if unknown := [name or "(empty)" for name in names if name not in known]:
        raise _refuse(
            "header",
            f"The header has columns that the template does not have: {_listed(unknown)}.",
        )
    if len(set(names)) != len(names):
        raise _refuse("header", "The header has the same column twice.")
    if missing := [name for name in columns if name in required and name not in names]:
        raise _refuse("header", f"These columns are missing: {_listed(missing)}.")
    return names


def _listed(names: Sequence[str]) -> str:
    """A wrong file can have a whole text as its header."""
    shown = ", ".join(name[:40] for name in names[:5])
    return f"{shown}, …" if len(names) > 5 else shown


def _protect(cell: str) -> str:
    return f"'{cell}" if cell.startswith(_FORMULA) else cell


def write_table(columns: Sequence[str], rows: Iterable[Mapping[str, str]]) -> bytes:
    """With the mark at the start that makes Excel read it as UTF-8."""
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_protect(row.get(column, "")) for column in columns])
    return (_BOM + text.getvalue()).encode()
