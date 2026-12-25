"""The question set and the arithmetic of ``devtools.knowledge``. Nothing here needs a manual."""

import json
from collections import Counter
from typing import Any

from app.application.knowledge.documents import PieceKind
from app.application.knowledge.identifiers import identifiers
from app.application.knowledge.ranking import Candidate, Hit
from devtools.knowledge.load import MANUALS
from devtools.knowledge.measure import QUESTIONS, Row, first_right, numbers
from devtools.knowledge.targets import TARGETS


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
