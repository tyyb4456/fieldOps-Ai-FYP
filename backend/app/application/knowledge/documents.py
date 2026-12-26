"""What the knowledge base needs from a document, whatever library reads it (ADR 0014)."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.domain.knowledge.documents import PieceKind, Refusal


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


class TextReader(Protocol):
    def read(self, path: Path, numbers: Sequence[int]) -> tuple[Page, ...]:
        """The text of these pages. It raises ``CheckFailedError`` when even one cannot be read."""
        ...


class TextSplitter(Protocol):
    def __call__(self, pages: Sequence[Page], *, parts_list: bool) -> tuple[Piece, ...]: ...


class Embedder(Protocol):
    """Each method raises ``CheckFailedError`` when there is no model."""

    @property
    def name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class Reranker(Protocol):
    def scores(self, question: str, texts: Sequence[str]) -> Sequence[float]:
        """How well each text answers the question; more is better. Raises ``CheckFailedError`` when
        there is no model."""
        ...
