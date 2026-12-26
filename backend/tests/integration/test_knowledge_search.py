"""What a search finds and whom it answers, and who may open a document (ADR 0014, Part D)."""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update

from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.retrieval import SearchRequest, SearchResult, SearchScope
from app.application.knowledge.search import KnowledgeSearch
from app.domain.knowledge.documents import Audience, DocType, JobProblem
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import Asset, KnowledgeChunk, WorkOrder
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.knowledge.embedders import NoEmbedder
from tests.integration.signin import error_code
from tests.integration.test_intake import Http, http
from tests.integration.test_knowledge import (
    ADMIN,
    DETAILS,
    PATH,
    CountingEmbedder,
    Knowledge,
    knowledge,
    page_text,
)
from tests.integration.test_knowledge_text import Ids, _change, _next, _path, _publish, _published
from tests.integration.world import World

__all__ = ["http", "knowledge"]

pytestmark = pytest.mark.integration
SEARCH = "/knowledge/search"
TECHNICIAN, CUSTOMER = Role.TECHNICIAN, Role.CUSTOMER


def _ask(knowledge: Knowledge, query: str, *, role: Role = TECHNICIAN, **body: Any) -> Any:
    response = knowledge.http(role, SEARCH, {"query": query, **body})
    assert response.status_code == 200, response.json()
    return response.json()


def _versions(found: Any) -> list[str]:
    return [item["version_id"] for item in found["items"]]


def _retrieve(
    knowledge: Knowledge,
    query: str,
    audience: Audience,
    embedder: Any = None,
    reranker: Any = None,
) -> SearchResult:
    """As an agent does it."""
    return KnowledgeSearch(
        unit_of_work_factory(knowledge.session_factory), embedder or knowledge.embedder, reranker
    ).search(
        SearchScope(organization_id=knowledge.world.organization_id, audience=audience),
        SearchRequest(query=query),
    )


def _other(title: str, model: str | None = None, **values: Any) -> dict[str, Any]:
    equipment = [] if model is None else [{"manufacturer": "Acme", "model": model}]
    return {**DETAILS, "title": title, "equipment": equipment, **values}


# --- What is found ------------------------------------------------------------------------


def test_an_exact_code_comes_first(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    found = _ask(knowledge, "What does E7 mean?")

    first = found["items"][0]
    assert first["version_id"] == ids["version_id"]
    assert (first["title"], first["version"]) == (DETAILS["title"], "Rev. A")
    # Two short pages are one piece.
    assert (first["page_start"], first["page_end"], first["section"]) == (7, 8, "Part 7")
    assert "code E7." in first["excerpt"]
    # Not E70 or any other code, and all of it is found.
    assert found["identifiers_not_found"] == []
    assert found["complete"] is True


def test_a_question_without_a_code_is_found_by_meaning(knowledge: Knowledge) -> None:
    knowledge.reader.texts[5] = "# Noise\n\nReplace the worn bearing when the motor is loud."
    _published(knowledge)
    found = _ask(knowledge, "motor is loud, worn bearing")
    assert found["items"][0]["page_start"] == 5


def test_nothing_is_close_enough(knowledge: Knowledge) -> None:
    _published(knowledge)
    found = _ask(knowledge, "Zebra ZX-900 warranty")
    assert found == {"items": [], "identifiers_not_found": ["ZX-900"], "complete": True}


def test_a_filter_does_not_say_that_a_code_is_unknown(knowledge: Knowledge) -> None:
    _published(knowledge)
    found = _ask(knowledge, "E7", doc_type=DocType.PARTS.value)
    assert (found["items"], found["identifiers_not_found"]) == ([], [])


def test_only_the_published_version_is_found(knowledge: Knowledge) -> None:
    first = _published(knowledge)
    second = _next(knowledge, first)
    assert _versions(_ask(knowledge, "E7"))[0] == first["version_id"]

    _publish(knowledge, second)
    assert set(_versions(_ask(knowledge, "E7"))) == {second["version_id"]}

    knowledge.http(ADMIN, _path(second, "/revoke"), {"reason": "Wrong."})
    assert _ask(knowledge, "E7") == {
        "items": [],
        "identifiers_not_found": ["E7"],
        "complete": True,
    }


def test_another_organization_finds_nothing(knowledge: Knowledge, org_b: World) -> None:
    ids = _published(knowledge)
    elsewhere = replace(knowledge, http=Http(knowledge.http.app, org_b))
    for query in ("E7", page_text(7)):
        found = _ask(elsewhere, query)
        assert found["items"] == []
        # It does not say either that somebody else has it.
        assert "E7" in found["identifiers_not_found"]
    assert error_code(elsewhere.http(ADMIN, _path(ids, "/file"))) == (404, "NOT_FOUND")


def test_a_customer_only_gets_what_is_for_customers(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    for query in ("E7", page_text(7)):
        hidden = _retrieve(knowledge, query, Audience.CUSTOMER)
        assert hidden.results == ()
        assert "E7" in hidden.identifiers_not_found
        assert _retrieve(knowledge, query, Audience.TECHNICAL).results

    # A change of the document counts at once, in both directions.
    assert _change(knowledge, ids, audience="customer").status_code == 200
    assert _retrieve(knowledge, "E7", Audience.CUSTOMER).results
    assert _retrieve(knowledge, "E7", Audience.TECHNICAL).results
    assert _change(knowledge, ids, audience="technical").status_code == 200
    assert not _retrieve(knowledge, "E7", Audience.CUSTOMER).results


# --- Equipment ----------------------------------------------------------------------------


def test_the_job_decides_the_order_and_hides_nothing(knowledge: Knowledge) -> None:
    other = _published(knowledge, details=_other("Pump P-9", "P-9"))
    own = _published(knowledge, details=_other("Pump P-1", "P-1"))
    general = _published(knowledge, details=_other("All pumps"))
    with knowledge.session_factory.begin() as session:
        session.execute(
            update(Asset)
            .where(Asset.id == knowledge.world.ids[Asset])
            .values(manufacturer="ACME", model="P 1")
        )
    found = _ask(knowledge, "E7", role=ADMIN, work_order_id=str(knowledge.world.ids[WorkOrder]))
    applies = {item["version_id"]: item["applies"] for item in found["items"]}
    assert applies == {
        own["version_id"]: "this_equipment",
        general["version_id"]: "all_equipment",
        other["version_id"]: "other_equipment",
    }
    # Each document has one piece with the code. What fits less follows.
    assert _versions(found)[2] == other["version_id"]
    assert {item["applies"] for item in _ask(knowledge, "E7")["items"]} == {None}
    # A job that this person cannot see is no job.
    for job in (uuid4(), knowledge.world.ids[WorkOrder]):
        refused = knowledge.http(TECHNICIAN, SEARCH, {"query": "E7", "work_order_id": str(job)})
        assert error_code(refused) == (404, "NOT_FOUND")


# --- When the search does not fully work --------------------------------------------------


def test_without_an_embedder_only_codes_are_found(knowledge: Knowledge) -> None:
    _published(knowledge)
    off = NoEmbedder()
    exact = _retrieve(knowledge, "E7", Audience.TECHNICAL, off)
    assert (len(exact.results) > 0, exact.complete) == (True, False)
    nothing = _retrieve(knowledge, "the pump is loud", Audience.TECHNICAL, off)
    assert (nothing.results, nothing.complete) == ((), False)


def test_vectors_of_another_model_are_never_compared(knowledge: Knowledge) -> None:
    _published(knowledge)
    newer = CountingEmbedder("newer")
    same_words = _retrieve(knowledge, "Check the valve first", Audience.TECHNICAL, newer)
    assert (same_words.results, same_words.complete) == ((), False)
    exact = _retrieve(knowledge, "E7", Audience.TECHNICAL, newer)
    assert (exact.results[0].page_start, exact.complete) == (7, False)

    # What a customer may not see does not matter for a customer.
    assert _retrieve(knowledge, "E7", Audience.CUSTOMER, newer).complete


def test_a_document_is_found_while_it_is_prepared_again(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    with knowledge.session_factory.begin() as session:
        session.execute(
            update(KnowledgeChunk)
            .where(
                KnowledgeChunk.document_version_id == UUID(ids["version_id"]),
                KnowledgeChunk.position > 5,
            )
            .values(embedding_model="old")
        )
    found = _ask(knowledge, "Check the valve first")
    assert found["complete"] is False
    assert found["items"]


# --- Who may ask --------------------------------------------------------------------------


def test_customers_have_no_search_and_no_file(knowledge: Knowledge) -> None:
    ids = _published(knowledge, details=_other("For all", audience="customer"))
    assert error_code(knowledge.http(CUSTOMER, SEARCH, {"query": "E7"})) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_code(knowledge.http(CUSTOMER, _path(ids, "/file"))) == (403, "PERMISSION_DENIED")


@pytest.mark.parametrize(
    "body",
    [
        {"query": " "},
        {"query": "x" * 301},
        {"query": "E7", "limit": 6},
        {"query": "E7", "organization_id": str(uuid4())},
        {"query": "E7", "audience": "technical"},
        {"query": "E7", "equipment_model": "P-1"},
    ],
)
def test_nobody_chooses_the_scope(knowledge: Knowledge, body: dict[str, Any]) -> None:
    assert knowledge.http(TECHNICIAN, SEARCH, body).status_code in (400, 422)


# --- Opening ------------------------------------------------------------------------------


def _open(knowledge: Knowledge, ids: Ids, role: Role) -> Any:
    return knowledge.http(role, _path(ids, "/file"))


def test_who_may_open_which_version(knowledge: Knowledge) -> None:
    knowledge.inspector.cleans = True
    first = _published(knowledge)
    second = _next(knowledge, first)
    opened = _open(knowledge, first, TECHNICIAN)
    assert opened.status_code == 200
    assert opened.content.startswith(b"%PDF-")
    assert opened.headers["content-type"] == "application/pdf"
    assert opened.headers["x-content-type-options"] == "nosniff"
    assert opened.headers["content-disposition"].startswith('attachment; filename="manual.pdf"')
    assert "no-store" in opened.headers["cache-control"]
    # Not published yet: only for the admin who has to compare it with its text.
    assert error_code(_open(knowledge, second, TECHNICIAN)) == (404, "NOT_FOUND")
    assert _open(knowledge, second, ADMIN).status_code == 200

    _publish(knowledge, second)
    assert error_code(_open(knowledge, first, TECHNICIAN)) == (404, "NOT_FOUND")
    assert _open(knowledge, first, ADMIN).status_code == 200

    knowledge.http(ADMIN, _path(second, "/revoke"), {"reason": "Wrong."})
    assert error_code(_open(knowledge, second, TECHNICIAN)) == (404, "NOT_FOUND")
    assert _open(knowledge, second, ADMIN).status_code == 200
    knowledge.http(ADMIN, _path(second, "/file"), method="DELETE")
    assert error_code(_open(knowledge, second, ADMIN)) == (404, "NOT_FOUND")
    assert knowledge.files() == {first["version_id"], f"{first['version_id']}-open"}


def test_what_was_not_checked_or_not_cleaned_is_never_opened(knowledge: Knowledge) -> None:
    waiting = knowledge.upload()
    assert error_code(_open(knowledge, waiting, ADMIN)) == (404, "NOT_FOUND")
    # The check worked, and the copy did not: the file that was uploaded is not given out instead.
    ids = _published(knowledge)
    assert error_code(_open(knowledge, ids, ADMIN)) == (404, "NOT_FOUND")
    assert knowledge.http(ADMIN, f"{PATH}/{ids['document_id']}").status_code == 200


# --- The second model ---------------------------------------------------------------------


class ByWord:
    """A text with this word is a good answer, and every other text is a bad one."""

    def __init__(self, word: str) -> None:
        self.word = word
        self.asked: list[str] = []

    def scores(self, question: str, texts: Sequence[str]) -> list[float]:
        self.asked.append(question)
        return [5.0 if self.word in text else -9.0 for text in texts]


class NotThere:
    def scores(self, question: str, texts: Sequence[str]) -> list[float]:
        raise CheckFailedError(JobProblem.EMBEDDER_UNAVAILABLE)


def test_the_second_model_decides_about_the_order_and_the_answer(knowledge: Knowledge) -> None:
    knowledge.reader.texts[5] = "# Noise\n\nReplace the worn bearing when the motor is loud."
    knowledge.reader.texts[6] = "# Oil\n\nThe motor needs new oil when the motor is loud, loud."
    _published(knowledge)
    question = "motor is loud, worn bearing"

    def pages(reranker: Any) -> list[int]:
        found = _retrieve(knowledge, question, Audience.TECHNICAL, reranker=reranker)
        return [one.page_start for one in found.results]

    assert pages(None)[0] == 5
    assert pages(ByWord("new oil"))[0] == 6
    # Close in its words, but no answer.
    assert pages(ByWord("nowhere")) == []
    # Without its file, everything is as it was before.
    assert pages(NotThere()) == pages(None)


def test_a_known_code_does_not_wait_for_the_second_model(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    reranker = ByWord("nowhere")
    found = _retrieve(knowledge, "What does E7 mean?", Audience.TECHNICAL, reranker=reranker)

    assert str(found.results[0].document_version_id) == ids["version_id"]
    assert reranker.asked == []


def test_a_version_revoked_while_the_second_model_reads_is_not_found(knowledge: Knowledge) -> None:
    knowledge.reader.texts[5] = "# Noise\n\nReplace the worn bearing when the motor is loud."
    ids = _published(knowledge)

    class Slow(ByWord):
        def scores(self, question: str, texts: Sequence[str]) -> list[float]:
            knowledge.http(ADMIN, _path(ids, "/revoke"), {"reason": "Wrong."})
            return super().scores(question, texts)

    slow = Slow("bearing")
    found = _retrieve(knowledge, "loud motor bearing", Audience.TECHNICAL, reranker=slow)
    assert slow.asked
    assert found.results == ()
