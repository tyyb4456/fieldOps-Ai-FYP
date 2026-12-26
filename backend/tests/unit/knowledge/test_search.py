"""What the search does with what the database has found."""

from typing import Any
from uuid import UUID, uuid4

import pytest

from app.application.knowledge.ranking import Candidate, Hit
from app.application.knowledge.registry import FoundText
from app.application.knowledge.retrieval import (
    NO_KNOWLEDGE,
    NOT_FULLY_SEARCHED,
    Applies,
    SearchResult,
    SearchScope,
)
from app.application.knowledge.search import (
    EXCERPT_LENGTH,
    TOGETHER,
    _cut,
    _evidence,
    applies,
    join,
)
from app.domain.knowledge.documents import Audience, DocType, Equipment, PieceKind


@pytest.mark.parametrize(
    ("maker", "model", "expected"),
    [
        ("Acme", "P-1", Applies.THIS_EQUIPMENT),
        # People type names by hand.
        ("ACME ", "p 1", Applies.THIS_EQUIPMENT),
        (None, "P1", Applies.THIS_EQUIPMENT),
        ("Other", "P-1", Applies.OTHER_EQUIPMENT),
        ("Acme", "P-11", Applies.OTHER_EQUIPMENT),
        ("Acme", None, None),
    ],
)
def test_whose_manual_it_is(maker: str | None, model: str | None, expected: Applies | None) -> None:
    scope = SearchScope(
        organization_id=uuid4(),
        audience=Audience.TECHNICAL,
        asset_manufacturer=maker,
        asset_model=model,
    )
    assert applies(scope, [Equipment("Acme", "P-1"), Equipment("Acme", "P-2")]) is expected
    assert applies(scope, []) is (None if model is None else Applies.ALL_EQUIPMENT)


def test_neighbours_say_nothing_twice() -> None:
    shared = "Switch the power off and wait five minutes."
    assert join([f"Step 1. {shared}", f"{shared} Step 2."]) == f"Step 1. {shared} Step 2."
    assert join(["One.", "Two."]) == "One.\n\nTwo."
    assert join([]) == ""


def test_a_cut_never_halves_a_value() -> None:
    assert _cut("Tighten to 120 Nm", 13) == "Tighten to"
    assert _cut("short", 13) == "short"


def test_nothing_found_is_not_the_same_as_not_searched() -> None:
    assert SearchResult().note == NO_KNOWLEDGE
    assert SearchResult(complete=False).note == NOT_FULLY_SEARCHED


def _text(**values: Any) -> FoundText:
    return FoundText(
        **{
            "id": uuid4(),
            "document_id": uuid4(),
            "document_version_id": uuid4(),
            "title": "Manual",
            "number": 1,
            "revision": None,
            "doc_type": DocType.MANUAL,
            "equipment": (),
            "section": "",
            "page_start": 1,
            "page_end": 1,
            "text": "x",
            "low_quality": False,
            **values,
        }
    )


def _hit(*pieces: FoundText, best: FoundText) -> Hit:
    found = {
        piece.id: Candidate(
            id=str(piece.id),
            document="1",
            position=at,
            section="",
            kind=PieceKind.TEXT,
            similarity=1,
        )
        for at, piece in enumerate(pieces)
    }
    return Hit(best=found[best.id], pieces=tuple(found.values()))


def test_what_answers_the_question_is_never_cut_for_its_neighbours() -> None:
    scope = SearchScope(organization_id=uuid4(), audience=Audience.TECHNICAL)
    before = _text(text="before " * 600, page_start=4, page_end=4)
    best = _text(text="Tighten to 120 Nm.", page_start=5, page_end=5)
    (one,) = _evidence([_hit(before, best, best=best)], {before.id: before, best.id: best}, scope)
    assert one.excerpt.endswith(best.text)
    assert (one.page_start, one.page_end) == (4, 5)

    before = _text(text="before " * 700)
    (one,) = _evidence([_hit(before, best, best=best)], {before.id: before, best.id: best}, scope)
    assert (one.excerpt, one.page_start, one.is_cut) == (best.text, 5, False)


def test_one_search_never_gives_too_much() -> None:
    scope = SearchScope(organization_id=uuid4(), audience=Audience.TECHNICAL)
    long = [_text(text="word " * 2000) for _ in range(5)]
    texts: dict[UUID, FoundText] = {one.id: one for one in long}
    found = _evidence([_hit(one, best=one) for one in long], texts, scope)
    assert all(len(one.excerpt) <= EXCERPT_LENGTH and one.is_cut for one in found)
    assert sum(len(one.excerpt) for one in found) <= TOGETHER
    # Revoked between the two queries.
    assert _evidence([_hit(long[0], best=long[0])], {}, scope) == ()
