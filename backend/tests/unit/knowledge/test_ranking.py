from app.application.knowledge.ranking import Candidate, rank
from app.domain.knowledge.documents import PieceKind


def _candidate(
    position: int,
    similarity: float,
    *,
    section: str | None = None,
    kind: PieceKind = PieceKind.TEXT,
    exact: int = 0,
    own_model: bool = False,
) -> Candidate:
    return Candidate(
        document="manual",
        position=position,
        section=section if section is not None else f"section {position}",
        kind=kind,
        similarity=similarity,
        identifiers=exact,
        own_model=own_model,
    )


def _found(*candidates: Candidate, limit: int = 5) -> list[int]:
    return [h.best.position for h in rank(candidates, limit=limit, min_similarity=0.5)]


def test_an_exact_match_beats_a_similar_text() -> None:
    assert _found(_candidate(1, 0.9), _candidate(2, 0.6, exact=1)) == [2, 1]


def test_the_page_that_explains_a_code_beats_the_wiring_diagram() -> None:
    diagram = _candidate(1, 0.9, kind=PieceKind.DIAGRAM, exact=1)
    contents = _candidate(2, 0.95, kind=PieceKind.CONTENTS, exact=1)

    assert _found(diagram, contents, _candidate(3, 0.6, exact=1)) == [3, 2, 1]


def test_the_own_model_comes_first() -> None:
    other = _candidate(1, 0.9, exact=1)

    assert _found(other, _candidate(2, 0.6, exact=1, own_model=True)) == [2, 1]


def test_neighbours_in_one_section_are_one_hit() -> None:
    hits = rank(
        [
            _candidate(4, 0.9, section="reset"),
            _candidate(5, 0.8, section="reset"),
            _candidate(6, 0.7, section="other"),
        ],
        limit=2,
        min_similarity=0.5,
    )

    assert [[p.position for p in hit.pieces] for hit in hits] == [[4, 5], [6]]


def test_a_hit_does_not_grow_into_a_chapter() -> None:
    hits = rank(
        [_candidate(i, 0.9 - i / 100, section="long") for i in range(8)],
        limit=1,
        min_similarity=0.5,
    )

    assert len(hits[0].pieces) == 3


def test_nothing_close_enough_is_nothing() -> None:
    assert _found(_candidate(1, 0.49)) == []
    assert _found(_candidate(1, 0.1, exact=1)) == [1]


def test_a_code_is_found_beside_the_name_of_the_model() -> None:
    both = _candidate(1, 0.6, exact=2)
    only_the_code = _candidate(2, 0.5, exact=1)

    assert _found(_candidate(3, 0.9), only_the_code, both) == [1, 2, 3]


def test_the_threshold_does_not_remove_single_pieces() -> None:
    assert _found(_candidate(1, 0.6), _candidate(2, 0.4)) == [1, 2]


def test_the_own_model_wins_when_two_fit_equally_well() -> None:
    assert _found(_candidate(1, 0.9), _candidate(2, 0.9, own_model=True)) == [2, 1]
    # A better answer still comes first.
    assert _found(_candidate(1, 0.95), _candidate(2, 0.9, own_model=True)) == [1, 2]
