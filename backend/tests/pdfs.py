"""Small PDFs, made by the test that needs them. No manual of a manufacturer is ever here."""

from typing import Any
from uuid import uuid4

import pymupdf

TEXT = "The pump does not start.\nCheck the power supply first."


def pdf(pages: int = 1, *, text: str = TEXT, password: str | None = None) -> bytes:
    """Every one is a different file."""
    document: Any = pymupdf.open()  # type: ignore[no-untyped-call]
    for _ in range(pages):
        document.new_page().insert_text((72, 72), text)
    document.set_metadata({"title": uuid4().hex})
    if password is None:
        return bytes(document.tobytes())
    return bytes(
        document.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password
        )
    )
