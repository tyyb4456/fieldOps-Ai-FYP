"""The question set and the arithmetic of ``devtools.knowledge``. Nothing here needs a manual."""

import json
from collections import Counter
from typing import Any
from uuid import uuid4

from app.application.knowledge.identifiers import identifiers
from app.application.knowledge.ranking import Candidate, Hit
from app.application.knowledge.retrieval import Applies, Evidence, SearchResult
from app.domain.knowledge.documents import DocType, PieceKind
from devtools.knowledge.built import (
    FRESH,
    SECOND,
    fresh_numbers,
    look,
    part_a_numbers,
    second_numbers,
)
from devtools.knowledge.load import MANUALS
from devtools.knowledge.measure import QUESTIONS, Row, first_right, numbers
from devtools.knowledge.targets import FRESH_TARGETS, SECOND_TARGETS, TARGETS


def _questions() -> list[dict[str, Any]]:
    loaded: list[dict[str, Any]] = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    return loaded


def test_the_question_set_is_complete() -> None:
    questions = _questions()
    manuals = {m["id"] for m in json.loads(MANUALS.read_text(encoding="utf-8"))}

    assert len({q["id"] for q in questions}) == len(questions)
    assert Counter(q["set"] for q in questions) == {
        "old": 49,
        "new": 57,
        "urdu": 15,
        "roman_urdu": 15,
    }
    for q in questions:
        assert {a["manual"] for a in q.get("answers", [])} <= manuals, q["id"]
        assert ("answers" in q) == (q["kind"] not in ("no_answer", "foreign")), q["id"]


def test_every_new_code_is_recognized() -> None:
    for q in _questions():
        if q["set"] == "new" and "exact" in q:
            assert q["exact"].lower() in {i.lower() for i in identifiers(q["text"])}, q["id"]


def _hit(manual: str, position: int) -> Hit:
    piece = Candidate(
        document=manual, position=position, section="", kind=PieceKind.TEXT, similarity=0.8
    )
    return Hit(best=piece, pieces=(piece,))


def test_an_answer_counts_only_in_its_own_manual() -> None:
    question = {"answers": [{"manual": "pump", "keys": ["dry running"]}]}
    texts = {("fan", 1): "Dry running", ("pump", 1): "Noise", ("pump", 2): "**Dry**  Running"}

    assert first_right(question, [_hit("fan", 1), _hit("pump", 1)], texts) == 0
    assert first_right(question, [_hit("fan", 1), _hit("pump", 2)], texts) == 2


def _row(set_: str, kind: str = "symptom", *, place: int = 1, best: float = 0.8) -> Row:
    question = {"set": set_, "kind": kind}
    if kind != "no_answer":
        question["answers"] = ""
    return Row(question=question, place=place, empty=False, warned=False, foreign=False, best=best)


def test_every_target_is_measured() -> None:
    rows = [_row("old"), _row("new", place=2), _row("new", "no_answer")]

    measured = numbers(rows, rows)

    assert {t.name for t in TARGETS} <= measured.keys()
    assert (measured["recall_new"], measured["mrr_new"]) == (1.0, 0.5)


# --- Part F: through the search of the app ------------------------------------------------------

_MANUALS = [
    {"id": "pump", "title": "Pump", "org": "A", "public": False, "models": ["P1"]},
    {"id": "fan", "title": "Fan", "org": "B", "public": False, "models": ["F1"]},
    {"id": "army", "title": "Army", "org": "A", "public": True, "models": []},
]


def _evidence(title: str, excerpt: str, applies: Applies | None = None) -> Evidence:
    return Evidence(
        document_id=uuid4(),
        document_version_id=uuid4(),
        chunk_id=uuid4(),
        document_title=title,
        document_version="Version 1",
        doc_type=DocType.MANUAL,
        section=None,
        page_start=1,
        page_end=1,
        excerpt=excerpt,
        applies=applies,
    )


def test_the_fresh_questions_are_complete_and_new() -> None:
    fresh = json.loads(FRESH.read_text(encoding="utf-8"))
    manuals = {m["id"] for m in json.loads(MANUALS.read_text(encoding="utf-8"))}

    assert len({q["id"] for q in fresh}) == len(fresh)
    assert Counter(q["set"] for q in fresh) == {
        "fresh": 94,
        "urdu": 40,
        "roman_urdu": 40,
        "other_model": 12,
    }
    assert not {q["text"] for q in fresh} & {q["text"] for q in _questions()}
    for q in fresh:
        assert {a["manual"] for a in q.get("answers", [])} <= manuals, q["id"]
        assert ("answers" in q) == (q["kind"] != "no_answer"), q["id"]
        assert "exact" not in q or q["exact"] in identifiers(q["text"]), q["id"]


def test_an_answer_of_the_app_is_looked_at() -> None:
    question = {"org": "A", "set": "fresh", "answers": [{"manual": "pump", "keys": ["dry run"]}]}
    result = SearchResult(
        results=(
            _evidence("Fan", "dry run", Applies.OTHER_EQUIPMENT),
            _evidence("Army", "nothing", Applies.THIS_EQUIPMENT),
            _evidence("Pump", "**Dry**  run", Applies.THIS_EQUIPMENT),
        ),
        identifiers_not_found=("E9",),
    )

    found = look(question, result, _MANUALS, "pump")

    # The fan is of the other organization, and the manual without models is for all equipment.
    assert (found.place, found.foreign, found.wrong_labels) == (3, 1, 1)
    assert (found.empty, found.warned) == (False, True)


def test_every_fresh_target_is_measured() -> None:
    question = {"org": "A", "set": "fresh", "kind": "x", "answers": []}
    rows = [look(question, SearchResult(results=()), _MANUALS, None)]

    assert {t.name for t in FRESH_TARGETS} == fresh_numbers(rows, rows).keys()
    assert {t.name for t in SECOND_TARGETS} == second_numbers(rows).keys()
    assert {t.name for t in TARGETS} == part_a_numbers(rows, rows).keys()


def test_the_second_questions_are_new() -> None:
    second = json.loads(SECOND.read_text(encoding="utf-8"))
    fresh = json.loads(FRESH.read_text(encoding="utf-8"))

    assert Counter(q["kind"] for q in second) == {"ordinary": 30, "no_answer": 20}
    assert len({q["id"] for q in second}) == len(second)
    assert not {q["text"] for q in second} & {q["text"] for q in [*fresh, *_questions()]}
