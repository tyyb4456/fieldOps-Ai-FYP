from pathlib import Path
from typing import Any

import pymupdf
import pytest

from app.application.knowledge.documents import UnreadableDocumentError
from app.infrastructure.knowledge.pdf import PyMuPDFLoader, clean


def _pdf(path: Path, pages: list[str], **options: Any) -> Path:
    document: Any = pymupdf.open()  # type: ignore[no-untyped-call]
    for text in pages:
        document.new_page().insert_text((72, 72), text)
    document.save(path, **options)
    return path


def test_pages_keep_their_numbers(tmp_path: Path) -> None:
    text = "The pump does not start.\nCheck the power supply first."
    path = _pdf(tmp_path / "a.pdf", [text, text, "", text.replace("pump", "fan")])

    pages = PyMuPDFLoader().load(path)

    assert [p.number for p in pages] == [1, 2, 3, 4]
    assert "fan" in pages[3].text


def test_a_scan_is_refused(tmp_path: Path) -> None:
    with pytest.raises(UnreadableDocumentError, match="scan"):
        PyMuPDFLoader().load(_pdf(tmp_path / "a.pdf", ["", "", "x"]))


def test_a_password_is_refused(tmp_path: Path) -> None:
    path = _pdf(
        tmp_path / "a.pdf",
        ["secret"],
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="u",
        owner_pw="o",
    )

    with pytest.raises(UnreadableDocumentError, match="password"):
        PyMuPDFLoader().load(path)


def test_something_else_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "a.pdf"
    path.write_bytes(b"this is no PDF")

    with pytest.raises(UnreadableDocumentError):
        PyMuPDFLoader().load(path)


def test_clean_keeps_a_table_row_on_one_line() -> None:
    text = "<!-- Start of picture text -->\nF1<br>Power fault<br>\n|a<br>b|<u>c</u>|"

    assert clean(text) == "F1\nPower fault\n\n|a b|c|"


def test_clean_removes_what_fills_up_a_table() -> None:
    row = "|**`72`**|**`MS51412-5`**|**`WASHER,FLAT.........................32`**|"

    assert clean(row) == "|72|MS51412-5|WASHER,FLAT.....32|"
