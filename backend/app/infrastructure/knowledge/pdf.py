"""PDF to Markdown with PyMuPDF.

The only file that may import it: PyMuPDF is AGPL-3.0 or paid, and must stay replaceable
(ADR 0014). It uses a lot of memory and reads files of strangers, so it does not belong into the
process of the API.
"""

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pymupdf

from app.application.knowledge.documents import Page, UnreadableDocumentError
from app.domain.knowledge.documents import Refusal

# Fewer characters than this on a page is a picture of a page, or an empty one.
_LITTLE_TEXT = 40
_PAGES_AT_ONCE = 10

_PICTURE = re.compile(r"<!-- (?:Start|End) of picture text -->")
_BREAK = re.compile(r"\s*<br\s*/?>\s*")
_TAGS = re.compile(r"</?(?:u|mark|sup|sub)>")
_ROW_MARKS = re.compile(r"[*`]+")
_ROW_SPACES = re.compile(r" {2,}")
# Kept long enough to be recognized as the dots of a table of contents.
_ROW_DOTS = re.compile(r"\.(?:\s?\.){5,}")
_BLANK_LINES = re.compile(r"\n{3,}")


class PyMuPDFLoader:
    def load(self, path: Path) -> tuple[Page, ...]:
        with _opened(path) as document:
            return tuple(_pages(document, range(1, len(document) + 1)))


def read_pages(path: Path, numbers: Sequence[int]) -> tuple[Page, ...]:
    """Some pages of a file that has passed its check, so nobody looks again whether it is a scan:
    for a long document that takes longer than reading ten pages."""
    with _opened(path, is_checked=True) as document:
        return tuple(_pages(document, numbers))


def count_pages(path: Path, *, limit: int) -> int:
    """For the check of a new file: the same as ``load`` asks for, and not too many pages."""
    with _opened(path, limit=limit) as document:
        return len(document)


@contextmanager
def _opened(path: Path, *, limit: int | None = None, is_checked: bool = False) -> Iterator[Any]:
    """Raises ``UnreadableDocumentError``. With ``MemoryError``, nobody knows anything about the
    file."""
    try:
        document: Any = pymupdf.open(path, filetype="pdf")  # type: ignore[no-untyped-call]
    except Exception as error:
        raise _unreadable(error) from error
    with document:
        if document.needs_pass:
            raise UnreadableDocumentError(Refusal.PASSWORD, "The PDF is protected by a password.")
        if limit is not None and len(document) > limit:
            raise UnreadableDocumentError(
                Refusal.TOO_MANY_PAGES, f"The PDF has more than {limit} pages."
            )
        try:
            is_scanned = not is_checked and _is_scanned(document)
        except Exception as error:
            raise _unreadable(error) from error
        if len(document) == 0:
            raise UnreadableDocumentError(Refusal.UNREADABLE, "The PDF has no pages.")
        if is_scanned:
            raise UnreadableDocumentError(
                Refusal.NO_TEXT,
                "The PDF is a scan without text. Upload a version whose text can be selected.",
            )
        yield document


def _unreadable(error: Exception) -> Exception:
    # MuPDF says "malloc (… bytes) failed", as an error like any other.
    if isinstance(error, MemoryError) or "alloc" in str(error):
        return MemoryError()
    return UnreadableDocumentError(Refusal.UNREADABLE, "The file is not a PDF that can be read.")


def _is_scanned(document: Any) -> bool:
    empty = sum(len(page.get_text().strip()) < _LITTLE_TEXT for page in document)
    return empty * 2 > len(document)


def _pages(document: Any, numbers: Sequence[int]) -> Iterator[Page]:
    for start in range(0, len(numbers), _PAGES_AT_ONCE):
        wanted = [number - 1 for number in numbers[start : start + _PAGES_AT_ONCE]]
        # Text recognition off: it is slow, and it crashed in Spike B.
        parts = document.to_markdown(pages=wanted, page_chunks=True, use_ocr=False)
        for index, part in zip(wanted, parts, strict=True):
            yield Page(index + 1, clean(part["text"]))


def clean(markdown: str) -> str:
    """Without the marks that only this library writes, and without what fills up a table.

    A model reads 512 tokens. In a list of parts, half of them were stars, spaces and dots.
    """
    lines = _TAGS.sub("", _PICTURE.sub("", markdown)).splitlines()
    text = "\n".join(_row(x) if x.lstrip().startswith("|") else _BREAK.sub("\n", x) for x in lines)
    return _BLANK_LINES.sub("\n\n", "\n".join(x.rstrip() for x in text.splitlines())).strip()


def _row(line: str) -> str:
    # A row must stay on one line.
    text = _ROW_MARKS.sub("", _BREAK.sub(" ", line))
    return _ROW_SPACES.sub(" ", _ROW_DOTS.sub(".....", text))
