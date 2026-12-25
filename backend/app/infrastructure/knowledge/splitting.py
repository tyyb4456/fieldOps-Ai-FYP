"""Cuts a document into pieces: first at its headings, then at a size (Doc 07 §8)."""

import re
from collections.abc import Sequence
from itertools import pairwise

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from app.application.knowledge.documents import Page, Piece, PieceKind

_HEADINGS = [("#", "h1"), ("##", "h2"), ("###", "h3"), ("####", "h4")]
_PAGE = re.compile(r"<!-- page (\d+) -->")
_TABLE_LINE = re.compile(r"^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$")
_WARNING = re.compile(r"\b(?:WARNING|CAUTION|DANGER)\b")
_STEP = re.compile(r"(?m)^\s*(?:[-*]\s+)?\d{1,2}[.)]\s+\S")
_DIAGRAM = re.compile(r"\b(?:wiring|schematic|ladder|connection)s?\s+diagram", re.IGNORECASE)
_LEADER = re.compile(r"(?:\.\s?){5,}")
_SHORTEST = 20
_SECTION_LENGTH = 500


def split(
    pages: Sequence[Page], *, size: int, overlap: int, parts_list: bool = False
) -> tuple[Piece, ...]:
    """``parts_list``: rows with dots are parts there, and not a table of contents."""
    written = [page for page in pages if page.text.strip()]
    if not written:
        return ()
    before = {b.number: a.number for a, b in pairwise(written)}
    text = "\n\n".join(f"<!-- page {p.number} -->\n{_no_marks(p.text)}" for p in written)
    sections = MarkdownHeaderTextSplitter(_HEADINGS, strip_headers=False).split_text(text)
    chunks = RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=overlap).split_documents(
        sections
    )

    pieces: list[Piece] = []
    page = written[0].number
    header: tuple[str, str] | None = None
    section = ""
    for chunk in chunks:
        previous, section = section, _section(chunk.metadata)
        if section != previous:
            header = None
        marks = [(m.start(), int(m.group(1))) for m in _PAGE.finditer(chunk.page_content)]
        first = page
        if marks:
            position, first = marks[0]
            if chunk.page_content[:position].strip():
                first = before.get(first, first)
            page = marks[-1][1]
        content = re.sub(r"\n{3,}", "\n\n", _PAGE.sub("", chunk.page_content)).strip()
        lines = content.splitlines()
        if header and _starts_inside_a_table(lines):
            content = "\n".join((*header, content))
        header = _last_table_header(lines) or header
        if len(content) < _SHORTEST:
            continue
        pieces.append(
            Piece(
                position=len(pieces),
                text=content,
                section=section,
                page_start=first,
                page_end=page,
                kind=_kind(content, section, parts_list=parts_list),
            )
        )
    return tuple(pieces)


def with_context(piece: Piece, *, title: str, models: Sequence[str]) -> str:
    """The text that is embedded: a table alone does not say which machine it is about."""
    name = f"{title} ({', '.join(models)})" if models else title
    return (
        f"[{name} | {piece.section}]\n{piece.text}" if piece.section else f"[{name}]\n{piece.text}"
    )


def _no_marks(text: str) -> str:
    # A document could contain our own page marks and so claim a wrong page.
    return _PAGE.sub("", text)


def _section(headings: dict[str, str]) -> str:
    names = [
        re.sub(r"[*_`]+", "", headings[key]).strip() for _, key in _HEADINGS if key in headings
    ]
    return " > ".join(name for name in names if name)[:_SECTION_LENGTH]


def _starts_inside_a_table(lines: list[str]) -> bool:
    return (
        bool(lines)
        and lines[0].lstrip().startswith("|")
        and not (len(lines) > 1 and _TABLE_LINE.match(lines[1]))
    )


def _last_table_header(lines: list[str]) -> tuple[str, str] | None:
    found = None
    for line, following in pairwise(lines):
        if line.lstrip().startswith("|") and _TABLE_LINE.match(following):
            found = (line, following)
    return found


def _kind(text: str, section: str, *, parts_list: bool) -> PieceKind:
    lines = [line for line in text.splitlines() if line.strip()]
    if not parts_list and sum(bool(_LEADER.search(line)) for line in lines) >= 4:
        return PieceKind.CONTENTS
    if _DIAGRAM.search(section) or _DIAGRAM.search(text[:200]):
        return PieceKind.DIAGRAM
    if sum(line.lstrip().startswith("|") for line in lines) * 2 > len(lines):
        return PieceKind.TABLE
    if _WARNING.search(text):
        return PieceKind.WARNING
    return PieceKind.PROCEDURE if len(_STEP.findall(text)) >= 2 else PieceKind.TEXT
