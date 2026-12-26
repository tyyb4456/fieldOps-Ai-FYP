"""The sources of answers and findings, from the document to the screen (ADR 0014, Part E)."""

import json
import time
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from app.application.context import ActorContext
from app.application.conversations.run_ports import StartedRun
from app.application.conversations.runs import CancelRun
from app.application.knowledge.sources import ShownSource, SourceState
from app.domain.conversations.enums import RunEventType, RunOutcome
from app.domain.organizations.enums import Role
from app.domain.workflows.investigation import (
    Confidence,
    Finding,
    Findings,
    InvestigationOutcome,
    InvestigationStatus,
)
from devtools.fake_model import Call
from tests.evidence import EV_1, EV_2, numbered
from tests.integration.test_conversations import Chats
from tests.integration.test_intake import http, key, make_intake
from tests.integration.test_knowledge import (
    ADMIN,
    DETAILS,
    Knowledge,
    knowledge,
)
from tests.integration.test_knowledge_text import Ids, _next, _path, _publish, _published
from tests.integration.test_technician_agent import TechnicianAssistant
from tests.integration.test_work import Work
from tests.integration.world import World

__all__ = ["http", "knowledge"]

pytestmark = pytest.mark.integration
E7 = Call("search_technical_knowledge", '{"query": "E7"}')
FOR_CUSTOMERS = Call("search_customer_knowledge", '{"query": "E7"}')
SAID = f"Check the valve [{EV_1}]."


@pytest.fixture(autouse=True)
def ids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.ai.citations.secrets", SimpleNamespace(token_hex=lambda size: Reader.next_id(size))
    )


class Reader(TechnicianAssistant):
    """The agents, with the real search in the real documents."""

    next_id = staticmethod(numbered())

    def __init__(self, chats: Chats, found: Knowledge) -> None:
        super().__init__(chats)
        self.documents = found

    def work(self, **options: Any) -> None:
        # Every answer starts with the same number.
        Reader.next_id = staticmethod(numbered())
        self.responder._knowledge = self.documents.http.app.state.knowledge
        super().work(**options)

    def last(self, chat: UUID, actor: ActorContext) -> Any:
        return self.history(chat, actor)[-1]

    def sources(self, chat: UUID, actor: ActorContext) -> list[ShownSource]:
        return list(self.last(chat, actor).sources)


@pytest.fixture
def reader(session_factory: Any, org_a: World, knowledge: Knowledge) -> Reader:
    return Reader(Chats(Work(make_intake(session_factory, org_a))), knowledge)


def _state(reader: Reader, chat: UUID) -> tuple[SourceState, str | None]:
    (source,) = reader.sources(chat, reader.work_.technician)
    return source.state, None if source.opens is None else str(source.opens)


def test_an_answer_is_saved_with_its_source(reader: Reader) -> None:
    version = _published(reader.documents)
    chat = reader.general()
    run = reader.ask(chat, [E7], [SAID])

    answer = reader.last(chat, reader.work_.technician)
    assert (answer.content, answer.outcome) == ("Check the valve.", RunOutcome.COMPLETED)
    (shown,) = answer.sources
    assert (shown.source.title, shown.source.version) == (DETAILS["title"], "Rev. A")
    assert (shown.source.page_start, shown.source.page_end) == (7, 8)
    assert (shown.state, str(shown.opens)) == (SourceState.CURRENT, version["version_id"])

    events = reader.events(run, actor=reader.work_.technician)
    assert "ev-" not in json.dumps([dict(one.payload) for one in events])
    kinds = [one.type for one in events]
    assert kinds.index(RunEventType.SOURCES) > kinds.index(RunEventType.TEXT_DELTA)


def test_an_old_answer_says_whether_its_source_still_counts(reader: Reader) -> None:
    documents = reader.documents
    first = _published(documents)
    chat = reader.general()
    reader.ask(chat, [E7], [SAID])

    second = _next(documents, first)
    assert _state(reader, chat) == (SourceState.CURRENT, first["version_id"])
    _publish(documents, second)
    assert _state(reader, chat) == (SourceState.REPLACED, second["version_id"])
    # The chunks of the first version are gone, and the answer still says what it was.
    (source,) = reader.sources(chat, reader.work_.technician)
    assert source.source.version == "Rev. A"

    documents.http(ADMIN, _path(second, "/revoke"), {"reason": "Wrong."})
    assert _state(reader, chat) == (SourceState.REPLACED, None)
    documents.http(ADMIN, _path(first, "/revoke"), {"reason": "Wrong."})
    assert _state(reader, chat) == (SourceState.WITHDRAWN, None)


def test_found_and_not_named(reader: Reader) -> None:
    chat = reader.general()
    reader.ask(chat, [E7], ["Nothing."])
    assert reader.last(chat, reader.work_.technician).sources is None
    _published(reader.documents)
    reader.ask(chat, [E7], ["Check the valve."])
    assert reader.last(chat, reader.work_.technician).sources == ()


def test_an_answer_that_was_stopped_keeps_its_sources(reader: Reader) -> None:
    _published(reader.documents)
    chat, technician = reader.general(), reader.work_.technician
    started: list[StartedRun] = []
    send = reader.send

    def remember(*arguments: Any, **options: Any) -> StartedRun:
        started.append(send(*arguments, **options))
        return started[-1]

    reader.send = remember  # type: ignore[method-assign]

    def stop() -> None:
        # The model is faster than what saves its text.
        give_up = time.monotonic() + 20
        while RunEventType.SOURCES not in {
            one.type for one in reader.events(started[0], actor=technician)
        }:
            assert time.monotonic() < give_up
            time.sleep(0.05)
        CancelRun(reader.uow).execute(technician, chat, started[0].run_id, idempotency_key=key())

    reader.ask(chat, [E7], [f"{SAID} Then", stop, " open it."])
    answer = reader.last(chat, technician)
    assert answer.outcome is RunOutcome.CANCELLED
    assert answer.content.startswith("Check the valve.")
    assert [one.source.title for one in answer.sources] == [DETAILS["title"]]


def _for_customers(documents: Knowledge) -> Ids:
    return _published(documents, details={**DETAILS, "title": "For all", "audience": "customer"})


def test_customers_read_only_their_documents_and_get_no_link(reader: Reader) -> None:
    documents, customer = reader.documents, reader.customer
    _published(documents)
    chat = reader.chats.known_id
    reader.ask(chat, [FOR_CUSTOMERS], ["I have no document about it."], actor=customer)
    assert reader.found()["results"] == []
    # Not even that there is one.
    assert reader.found()["identifiers_not_found"] == ["E7"]
    assert DETAILS["title"] not in reader.heard()

    _for_customers(documents)
    run = reader.ask(chat, [FOR_CUSTOMERS], [SAID], actor=customer)
    (source,) = reader.sources(chat, customer)
    assert (source.source.title, source.state) == ("For all", SourceState.CURRENT)
    assert source.opens is None

    page = documents.http(Role.CUSTOMER, f"/conversations/{chat}/messages").json()
    (shown,) = page["items"][-1]["sources"]
    assert (shown["document_id"], shown["version_id"]) == (None, None)
    assert (shown["title"], shown["page_start"], shown["state"]) == ("For all", 7, "current")
    stream = documents.http(Role.CUSTOMER, f"/conversations/{chat}/runs/{run.run_id}/events").text
    assert "event: sources" in stream
    assert "version_id" not in stream
    assert "document_id" not in stream


def test_a_finding_shows_its_source(reader: Reader) -> None:
    documents, work = reader.documents, reader.work_
    version = _published(documents)
    complaint_id = work.started()
    job = work.order(complaint_id)
    reference = {
        "evidence_id": EV_1,
        "document_id": version["document_id"],
        "version_id": version["version_id"],
        "title": DETAILS["title"],
        "version": "Rev. A",
        "page_start": 7,
        "page_end": 8,
        "section": "Part 7",
        "chunk_id": None,
    }
    with work.uow(work.workflow) as uow:
        uow.artifacts.add_investigation(
            {
                "complaint_id": complaint_id,
                "work_order_id": job.id,
                "workflow_run_id": work.run(complaint_id).id,
                "outcome": InvestigationOutcome(
                    status=InvestigationStatus.COMPLETED,
                    summary="The valve.",
                    findings=Findings(
                        hypotheses=(
                            Finding("The valve is closed.", (EV_1, EV_2)),
                            Finding("A guess."),
                        ),
                        confidence=Confidence.LOW,
                    ),
                    # Two parts of the same pages.
                    evidence=(reference, {**reference, "evidence_id": EV_2}),
                ),
            }
        )
        uow.commit()

    def shown() -> list[dict[str, Any]]:
        body = documents.http(Role.TECHNICIAN, f"/work-orders/{job.id}").json()
        found: list[dict[str, Any]] = body["investigation"]["hypotheses"]
        return found

    first, guess = shown()
    assert guess == {"text": "A guess.", "sources": []}
    assert first["sources"] == [
        {
            "title": DETAILS["title"],
            "version": "Rev. A",
            "page_start": 7,
            "page_end": 8,
            "state": "current",
            "document_id": version["document_id"],
            "version_id": version["version_id"],
        }
    ]
    documents.http(ADMIN, _path(version, "/revoke"), {"reason": "Wrong."})
    assert shown()[0]["sources"][0]["state"] == "withdrawn"
