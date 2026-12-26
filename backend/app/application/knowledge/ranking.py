"""The order of what a search has found (ADR 0014).

A question with an error code or a part number is about exactly that, so pieces which contain it
come first. Among them the user's own model comes first, then text that explains, and diagrams and
tables of contents come last: they name every code of a machine and explain none. Everything else is
ordered by meaning: searching for ordinary words as well made the results worse.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from app.domain.knowledge.documents import PieceKind

NAMES_BUT_DOES_NOT_EXPLAIN = frozenset({PieceKind.DIAGRAM, PieceKind.CONTENTS})


@dataclass(frozen=True, slots=True, kw_only=True)
class Candidate:
    # Only for the caller, to find it again.
    id: str = ""
    document: str
    position: int
    section: str
    kind: PieceKind
    # Cosine similarity to the question, -1 to 1, or the score of the reranker.
    similarity: float
    # How many identifiers of the question it contains.
    identifiers: int = 0
    own_model: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Hit:
    """The best piece, and those next to it in the same section that were found too."""

    best: Candidate
    pieces: tuple[Candidate, ...]


def _order(candidate: Candidate) -> tuple[int, bool, bool, float, bool]:
    return (
        -candidate.identifiers,
        candidate.identifiers > 0 and not candidate.own_model,
        candidate.kind in NAMES_BUT_DOES_NOT_EXPLAIN,
        -candidate.similarity,
        # The same page is often in the manuals of several models.
        not candidate.own_model,
    )


def rank(candidates: Iterable[Candidate], *, limit: int, min_similarity: float) -> tuple[Hit, ...]:
    """At most ``limit`` hits, or none when nothing is close enough to the question.

    The similarity decides only whether there is an answer at all. It does not remove single
    pieces: the right one is often a little further away than the first.
    """
    found = list(candidates)
    if not any(c.identifiers or c.similarity >= min_similarity for c in found):
        return ()
    hits: list[list[Candidate]] = []
    for candidate in sorted(found, key=_order):
        neighbours = next((hit for hit in hits if _touches(hit, candidate)), None)
        if neighbours is not None:
            neighbours.append(candidate)
        elif len(hits) < limit:
            hits.append([candidate])
    return tuple(
        Hit(best=hit[0], pieces=tuple(sorted(hit, key=lambda c: c.position))) for hit in hits
    )


# A hit may not grow into a chapter: an agent gets a few pieces, not a document.
_MOST_PIECES = 3


def _touches(hit: list[Candidate], other: Candidate) -> bool:
    return len(hit) < _MOST_PIECES and any(
        c.document == other.document
        and c.section == other.section
        and abs(c.position - other.position) == 1
        for c in hit
    )
