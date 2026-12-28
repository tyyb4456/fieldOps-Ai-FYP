"""Rows and files, compared (ADR 0016). What a row needs is in ``integration/test_backup``."""

import os
from pathlib import Path

import app.infrastructure.database.models  # noqa: F401 - registers the tables
from app.infrastructure.database.base import Base
from app.infrastructure.storage.inventory import SOURCES, ExpectedFile, compare, sha256_of


def test_every_table_with_files_is_known() -> None:
    """The files of a forgotten table would not be in the backup, and nobody would notice it before
    the restore."""
    with_files = {
        table.name for table in Base.metadata.tables.values() if "storage_key" in table.columns
    }
    assert with_files == set(SOURCES)


def _file(folder: Path, key: str, content: bytes, *, old: bool = True) -> None:
    path = folder / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if old:
        os.utime(path, (0, 0))


def test_what_is_missing_damaged_or_without_a_row(tmp_path: Path) -> None:
    for key in (
        "a/same.jpg",
        "a/shorter.jpg",
        "a/changed.jpg",
        "a/extra.jpg",
        ".work/x/document.pdf",
    ):
        _file(tmp_path, key, b"content")
    _file(tmp_path, "a/new.jpg", b"content", old=False)
    _file(tmp_path, "a/0123.part", b"content")
    good = sha256_of(tmp_path / "a/same.jpg")
    expected = {
        file.key: file
        for file in (
            ExpectedFile(key="a/same.jpg", size=7, sha256=good),
            ExpectedFile(key="a/shorter.jpg", size=8, sha256=good),
            ExpectedFile(key="a/changed.jpg", size=7, sha256="0" * 64),
            ExpectedFile(key="a/gone.jpg", size=7),
            ExpectedFile(key="a/perhaps.jpg", is_needed=False),
        )
    }

    quick = compare(expected, tmp_path)
    assert (quick.expected, quick.lost) == (4, 2)
    assert quick.missing == ("a/gone.jpg",)
    assert quick.damaged == ("a/shorter.jpg",)
    # Not the copy for a scan, not one that is being written, and not one that is only an hour old:
    # its row may come at any moment.
    assert quick.without_row == ("a/extra.jpg",)

    assert compare(expected, tmp_path, read_all=True).damaged == ("a/changed.jpg", "a/shorter.jpg")


def test_a_folder_that_is_not_there(tmp_path: Path) -> None:
    found = compare({"a": ExpectedFile(key="a")}, tmp_path / "nowhere")
    assert (found.missing, found.without_row) == (("a",), ())
