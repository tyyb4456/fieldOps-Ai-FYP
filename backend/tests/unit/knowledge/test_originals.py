"""The copy of a PDF that people may open: nothing in it runs, starts, sends or hides a file."""

from pathlib import Path
from typing import Any, cast

import pymupdf
import pytest

from app.application.files import FileMissingError
from app.application.knowledge.checks import CLEANED_NAME
from app.application.knowledge.originals import delete_files, original_key, save_original
from app.infrastructure.knowledge.inspector import SubprocessPdfInspector
from app.infrastructure.storage.local import LocalFileStorage
from tests.pdfs import TEXT, pdf

KEY = "knowledge/a/b.pdf"


def _hostile(tmp_path: Path) -> Path:
    document: Any = pymupdf.open(stream=pdf(2), filetype="pdf")  # type: ignore[no-untyped-call]
    document.embfile_add("tool.exe", b"MZ-attachment")
    page, rect = document[0], cast("Any", pymupdf.Rect)
    page.add_file_annot((50, 50), b"MZ-annotation", "other.exe")
    page.insert_link(
        {"kind": pymupdf.LINK_URI, "from": rect(0, 0, 50, 50), "uri": "https://a.example"}
    )
    page.insert_link({"kind": pymupdf.LINK_LAUNCH, "from": rect(0, 60, 50, 90), "file": "calc.exe"})
    catalog = document.pdf_catalog()
    document.xref_set_key(catalog, "OpenAction", "<</S/JavaScript/JS(app.alert\\(1\\))>>")
    document.xref_set_key(page.xref, "AA", "<</O<</S/JavaScript/JS(app.alert\\(2\\))>>>>")
    document.xref_set_key(document[1].xref, "AA", "<</O<</S/SubmitForm/F(https://b.example)>>>>")
    # The same name, written in another way.
    hidden = document.get_new_xref()
    document.update_object(hidden, "<</S/Java#53cript/JS(app.alert\\(3\\))>>")
    document.xref_set_key(document[1].xref, "PA", f"{hidden} 0 R")
    path = tmp_path / "document.pdf"
    document.save(path)
    return path


def _objects(path: Path) -> str:
    document: Any = pymupdf.open(path)  # type: ignore[no-untyped-call]
    with document:
        return "\n".join(document.xref_object(n) for n in range(1, document.xref_length()))


def test_the_copy_has_the_text_and_nothing_that_acts(tmp_path: Path) -> None:
    path = _hostile(tmp_path)
    before = path.read_bytes()
    assert all(word in _objects(path) for word in ("JavaScript", "Launch", "EmbeddedFile"))

    # With the real process and its limits.
    assert SubprocessPdfInspector().inspect(path) == 2

    cleaned = path.with_name(CLEANED_NAME)
    objects = _objects(cleaned)
    for word in ("JavaScript", "Launch", "SubmitForm", "app.alert", "calc.exe"):
        assert word not in objects, word
    # What is left of a name points to nothing.
    assert "https://a.example" in objects
    assert b"MZ-a" not in cleaned.read_bytes()
    document: Any = pymupdf.open(cleaned)  # type: ignore[no-untyped-call]
    with document:
        assert document.embfile_count() == 0
        assert [page.get_text().strip() for page in document] == [TEXT, TEXT]
    # The file itself stays as it was uploaded.
    assert path.read_bytes() == before


def test_what_cannot_be_cleaned_has_no_copy(tmp_path: Path, monkeypatch: Any) -> None:
    from app.infrastructure.knowledge import pdf as library

    path = _hostile(tmp_path)
    monkeypatch.setattr(library, "_disarm", lambda *_: None)
    assert not library.save_cleaned(path, tmp_path / CLEANED_NAME)
    assert not (tmp_path / CLEANED_NAME).exists()


def test_only_a_pdf_becomes_a_copy(tmp_path: Path) -> None:
    """The process that wrote it has opened the file of a stranger."""
    storage = LocalFileStorage(tmp_path / "storage")
    cleaned = tmp_path / CLEANED_NAME
    assert not save_original(storage, KEY, cleaned)
    cleaned.write_bytes(b"DATABASE_URL=secret")
    assert not save_original(storage, KEY, cleaned)
    with pytest.raises(FileMissingError):
        storage.read(original_key(KEY))

    cleaned.write_bytes(pdf())
    assert save_original(storage, KEY, cleaned)
    storage.save(KEY, b"uploaded")
    delete_files(storage, KEY)
    for key in (KEY, original_key(KEY)):
        with pytest.raises(FileMissingError):
            storage.read(key)
