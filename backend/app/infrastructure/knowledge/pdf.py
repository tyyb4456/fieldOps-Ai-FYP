"""PDF to Markdown with PyMuPDF.

The only file that may import it: PyMuPDF is AGPL-3.0 or paid, and must stay replaceable
(ADR 0014). It uses a lot of memory and reads files of strangers, so it does not belong into the
process of the API.
"""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf

from app.application.knowledge.documents import Page, UnreadableDocumentError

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
        try:
            document: Any = pymupdf.open(path, filetype="pdf")  # type: ignore[no-untyped-call]
        except Exception as error:
            raise UnreadableDocumentError("The file is not a PDF that can be read.") from error
        with document:
            if document.needs_pass:
                raise UnreadableDocumentError("The PDF is protected by a password.")
            if _is_scanned(document):
                raise UnreadableDocumentError(
                    "The PDF is a scan without text. Upload a version whose text can be selected."
                )
            return tuple(_pages(document))


def _is_scanned(document: Any) -> bool:
    empty = sum(len(page.get_text().strip()) < _LITTLE_TEXT for page in document)
    return empty * 2 > len(document)


def _pages(document: Any) -> Iterator[Page]:
    for start in range(0, len(document), _PAGES_AT_ONCE):
        numbers = list(range(start, min(start + _PAGES_AT_ONCE, len(document))))
        # Text recognition off: it is slow, and it crashed in Spike B.
        parts = document.to_markdown(pages=numbers, page_chunks=True, use_ocr=False)
        for number, part in zip(numbers, parts, strict=True):
            yield Page(number + 1, clean(part["text"]))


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
