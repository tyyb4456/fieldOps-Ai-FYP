"""What the knowledge base needs from a document, whatever library reads it (ADR 0014)."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from app.domain.knowledge.documents import Refusal


class UnreadableDocumentError(Exception):
    """The document cannot be used. The message is written for the person who uploaded it."""

    def __init__(self, refusal: Refusal, message: str) -> None:
        super().__init__(message)
        self.refusal = refusal


@dataclass(frozen=True, slots=True)
class Page:
    number: int
    # Markdown.
    text: str


class PieceKind(StrEnum):
    TEXT = "text"
    TABLE = "table"
    PROCEDURE = "procedure"
    WARNING = "warning"
    DIAGRAM = "diagram"
    # A table of contents or an index. It names everything and explains nothing.
    CONTENTS = "contents"


@dataclass(frozen=True, slots=True, kw_only=True)
class Piece:
    """The part of a document that is searched and cited."""

    position: int
    text: str
    section: str
    page_start: int
    page_end: int
    kind: PieceKind


class DocumentLoader(Protocol):
    def load(self, path: Path) -> tuple[Page, ...]: ...


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...
