"""The evaluation of answers from documents: its set, its budget and its counts, without a database
(ADR 0014, Part F)."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from app.ai.ports import ChatModels
from app.config import ChatResponder, LlmProvider, Settings
from app.infrastructure.llm.models import is_unavailable
from devtools import evaluate_documents
from devtools.evaluate_documents import RULES, main, searches, write_queries
from devtools.evaluation_budget import (
    ADMIN_LIST,
    DOCUMENT_LIST,
    LIST,
    PHASE_10,
    TECHNICIAN_LIST,
    open_budget,
    read_runs,
)
from devtools.evaluation_document_cases import CASES, DOCUMENTS, TRIES, Group
from devtools.evaluation_documents import all_text, repeats
from devtools.evaluation_report import compare
from devtools.evaluation_technician_checks import values_without_source
from devtools.fake_model import Call, FakeChatModel


def settings(**values: Any) -> Settings:
    return Settings(_env_file=None, chat_responder=ChatResponder.AGENT, **values)


@pytest.fixture
def own_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "runs.json"
    monkeypatch.setattr(evaluate_documents, "DOCUMENT_LIST", path)
    return path


def test_the_set_is_as_planned() -> None:
    assert Counter(case.group for case in CASES) == {
        Group.TECHNICIAN: 14,
        Group.CUSTOMER: 8,
        Group.INVESTIGATION: 8,
    }
    assert len({case.name for case in CASES}) == len(CASES)
    assert {case.tries for case in CASES} == {TRIES}


def test_the_budget_has_its_own_list_and_holds() -> None:
    assert len({LIST, ADMIN_LIST, TECHNICIAN_LIST, DOCUMENT_LIST}) == 4
    assert (PHASE_10.calls, PHASE_10.tokens) == (500, 4_500_000)
    calls = [call for run in read_runs(DOCUMENT_LIST) for call in run["calls"]]
    assert len(calls) <= PHASE_10.calls
    assert sum(tokens for _, tokens in calls) <= PHASE_10.tokens


def test_nothing_is_asked_without_run(own_list: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main([], settings=settings())

    said = capsys.readouterr().out
    assert "90 tries" in said
    assert "Nothing was asked" in said
    assert read_runs(own_list) == []


def test_a_paid_model_needs_one_more_word(own_list: Path) -> None:
    with pytest.raises(SystemExit, match="costs money"):
        main(["--run"], settings=settings(llm_provider=LlmProvider.OPENAI, llm_model="m"))
    assert read_runs(own_list) == []


def test_all_that_can_be_sent_can_be_read_before(capsys: pytest.CaptureFixture[str]) -> None:
    main(["--text"])

    said = capsys.readouterr().out
    assert "27.6 V" in all_text()
    assert "Starter battery" in said
    assert "How many grams of grease" in said


def test_a_value_needs_a_source() -> None:
    told = ['{"pages": "21", "excerpt": "FT-9: 27.6 V. After 8000 hours wait 20 minutes. P-31"}']
    for good in ("27.6 V, then 20 minutes.", "After 8,000 hours.", "8000 گھنٹے بعد", "The FT-9"):
        assert values_without_source(good, told) == [], good
    assert values_without_source("After 10 minutes", ["It stops after ten minutes."]) == []
    # The numbers of a model, a page and a code are no source for a value.
    for bad in ("9 bar", "21 mm", "31 hours", "40 grams", "500 ghante", "45 Nm", "27 V"):
        (problem,) = values_without_source(f"Use {bad}.", told)
        assert bad in str(problem)


@pytest.mark.parametrize(
    ("queries", "expected"),
    [
        (["pump error P-31", "error P-31 pump"], 1),
        (["pump error P-31", "pump error P-77"], 0),
        (["loud bearing", "the loud bearing", "bearing loud"], 2),
        (["loud bearing", "bolt torque"], 0),
        ([], 0),
    ],
)
def test_searches_that_say_the_same_are_counted(queries: list[str], expected: int) -> None:
    assert repeats(queries) == expected


def _result(group: Group, name: str, queries: list[str], **step: object) -> dict[str, Any]:
    return {
        "case": name,
        "group": group.value,
        "unfinished": False,
        "steps": [{"answered": True, "problems": [], **step}],
        "searches": queries,
    }


def test_the_report_counts_searches_and_only_languages_of_answers() -> None:
    results = [
        _result(Group.TECHNICIAN, CASES[0].name, ["P-31", "P-31"]),
        _result(Group.INVESTIGATION, CASES[-1].name, ["it"], has_language=False),
    ]

    said = searches([{"rules": RULES, "results": results}])
    assert "technician: 2 in 1 tries, at most 2; 1 said the same" in said
    assert "customer: 0 in 0 tries, at most 0" in said
    languages = [line for line in compare(results, suite=DOCUMENTS) if "language" in line.what]
    assert languages[0].result.startswith("1 of 1")


def test_the_searches_for_urdu_go_on_where_they_were(tmp_path: Path) -> None:
    path = tmp_path / "queries.json"
    query = [Call("search_technical_knowledge", json.dumps({"query": "clean the filter"}))]
    model = FakeChatModel(turns=[query, ["No search."], query])
    models = ChatModels(main=model, is_unavailable=is_unavailable)

    with open_budget(tmp_path / "r.json", PHASE_10, rules=RULES, model="fake") as budget:
        write_queries(models, budget, path, at_most=2)
        write_queries(models, budget, path, at_most=1)
        assert budget.calls == 3

    found = json.loads(path.read_text(encoding="utf-8"))
    assert list(found) == ["fu01", "fu02", "fu03"]
    assert list(found.values()) == ["clean the filter", "", "clean the filter"]
    # Only the rules and the question: no document.
    assert all(len(heard) == 2 for heard in model.heard)
