"""From the checked file to what can be found: the preparation, publishing, revoking, and what
happens when a worker dies or two admins are at it together."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.application.knowledge.background import PrepareForNewModel
from app.application.knowledge.prepare import MOST_UNREAD_PAGES, PrepareDocument
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import (
    IngestionJob,
    KnowledgeChunk,
    KnowledgeDocVersion,
    KnowledgePage,
    OutboxEvent,
)
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.knowledge.embedders import FakeEmbedder, NoEmbedder
from app.infrastructure.knowledge.scanners import FakeScanner
from app.infrastructure.knowledge.splitting import split_document
from app.infrastructure.repositories.knowledge import SqlKnowledgeDirectory, findable
from app.workers.jobs import Envelope, Services, check_document, prepare_document
from tests.integration.signin import FakeClerk, error_code
from tests.integration.test_intake import Http, http, key
from tests.integration.test_knowledge import (
    ADMIN,
    DETAILS,
    PATH,
    CountingEmbedder,
    Knowledge,
    knowledge,
)
from tests.integration.world import World
from tests.pdfs import pdf

__all__ = ["http", "knowledge"]

pytestmark = pytest.mark.integration
Ids = dict[str, str]


def _path(ids: Ids, action: str = "") -> str:
    return f"{PATH}/{ids['document_id']}/versions/{ids['version_id']}{action}"


def _found(knowledge: Knowledge) -> dict[str, set[str]]:
    """What a search could see now: the texts of each version."""
    found: dict[str, set[str]] = {}
    with knowledge.session_factory() as session:
        for chunk in session.scalars(
            select(KnowledgeChunk)
            .join(KnowledgeDocVersion, KnowledgeDocVersion.id == KnowledgeChunk.document_version_id)
            .where(*findable(knowledge.world.organization_id))
        ):
            assert chunk.embedding is not None
            found.setdefault(str(chunk.document_version_id), set()).add(
                f"{chunk.context} {chunk.text}"
            )
    return found


def _count(knowledge: Knowledge, model: Any, ids: Ids) -> int:
    with knowledge.session_factory() as session:
        return (
            session.scalar(
                select(func.count())
                .select_from(model)
                .where(model.document_version_id == UUID(ids["version_id"]))
            )
            or 0
        )


def _shown(knowledge: Knowledge, ids: Ids) -> dict[str, Any]:
    (version,) = [
        one for one in knowledge.document(ids)["versions"] if one["id"] == ids["version_id"]
    ]
    return dict(version)


def _publish(knowledge: Knowledge, ids: Ids, *, accept: bool = False, **options: Any) -> Any:
    return knowledge.http(ADMIN, _path(ids, "/publish"), {"accept_warnings": accept}, **options)


def _revoke(knowledge: Knowledge, ids: Ids, **options: Any) -> Any:
    return knowledge.http(ADMIN, _path(ids, "/revoke"), {"reason": "It is wrong."}, **options)


def _change(knowledge: Knowledge, ids: Ids, **values: Any) -> Any:
    body = {"expected_version": knowledge.document(ids)["version"], **values}
    return knowledge.http(ADMIN, f"{PATH}/{ids['document_id']}", body, method="PATCH")


def _ready(knowledge: Knowledge, **options: Any) -> Ids:
    ids = knowledge.upload(**options)
    knowledge.work_until_done()
    assert _shown(knowledge, ids)["is_ready"], _shown(knowledge, ids)
    return ids


def _published(knowledge: Knowledge, **options: Any) -> Ids:
    ids = _ready(knowledge, **options)
    assert _publish(knowledge, ids).status_code == 200
    return ids


def _next(knowledge: Knowledge, ids: Ids) -> Ids:
    path = f"{PATH}/{ids['document_id']}/versions"
    return _ready(knowledge, details={"revision": "Rev. B"}, path=path)


def _job(knowledge: Knowledge, ids: Ids) -> IngestionJob:
    with knowledge.session_factory() as session:
        return session.get_one(IngestionJob, UUID(_shown(knowledge, ids)["operation"]["id"]))


def _envelope(knowledge: Knowledge, ids: Ids) -> Envelope:
    """The latest event of the job of this version."""
    job = _job(knowledge, ids)
    with knowledge.session_factory() as session:
        event = session.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.aggregate_id == job.id)
            .order_by(OutboxEvent.created_at.desc())
            .limit(1)
        ).one()
    return Envelope(
        event_id=event.id,
        organization_id=knowledge.world.organization_id,
        record_id=job.id,
        attempt=1,
    )


def _checked(knowledge: Knowledge) -> Ids:
    """Its preparation was asked for, and nobody has started it."""
    ids = knowledge.upload()
    check_document(knowledge.services, knowledge.envelope(ids))
    assert _shown(knowledge, ids)["operation"]["type"] == "document_preparation"
    return ids


def _after_the_claim(knowledge: Knowledge, ids: Ids) -> None:
    job = {"operation_id": str(_job(knowledge, ids).id)}
    knowledge.change_job(job, claimed_until=datetime.now(UTC) - timedelta(seconds=1))


# --- The whole way ------------------------------------------------------------------------


def test_from_the_upload_to_what_can_be_found(knowledge: Knowledge, db_settings: Any) -> None:
    """With the real processes that open the PDF."""
    real = Services.build(
        db_settings, session_factory=knowledge.session_factory, provider=FakeClerk()
    )
    knowledge.services = replace(real, scanner=FakeScanner(), embedder=FakeEmbedder())
    ids = _ready(knowledge, content=pdf(12))
    assert _found(knowledge) == {}
    shown = _shown(knowledge, ids)
    assert (shown["status"], shown["warnings"]) == ("checked", [])
    assert shown["allowed_actions"] == ["publish", "prepare", "revoke"]
    assert shown["operation"]["status"] == "succeeded"

    page = knowledge.http(ADMIN, _path(ids, "/text?page=11")).json()
    assert (page["page"], page["page_count"], page["problem"]) == (11, 12, None)
    assert "The pump does not start." in page["text"]
    assert error_code(knowledge.http(ADMIN, _path(ids, "/text?page=13"))) == (404, "NOT_FOUND")

    same = key()
    answers = [_publish(knowledge, ids, key=same) for _ in range(2)]
    assert [answer.status_code for answer in answers] == [200, 200]
    assert set(_found(knowledge)) == {ids["version_id"]}
    assert _shown(knowledge, ids)["allowed_actions"] == ["prepare", "revoke"]
    assert [action for action, _ in knowledge.audit()][-3:] == [
        "knowledge.version_checked",
        "knowledge.version_prepared",
        "knowledge.version_published",
    ]
    assert not list(real.work_folder.iterdir())


def test_the_chunks_know_where_they_come_from(knowledge: Knowledge) -> None:
    ids = _ready(knowledge)
    with knowledge.session_factory() as session:
        chunks = session.scalars(
            select(KnowledgeChunk)
            .where(KnowledgeChunk.document_version_id == UUID(ids["version_id"]))
            .order_by(KnowledgeChunk.position)
        ).all()
    assert [(one.position, one.page_start, one.section) for one in chunks] == [
        (n - 1, n, f"Part {n}") for n in range(1, 13)
    ]
    assert chunks[0].context == f"[{DETAILS['title']} (P-1) | Part 1]"
    assert knowledge.embedder.texts[0] == f"{chunks[0].context}\n{chunks[0].text}"
    # "V-1" is one word and "E1" another, as they are written.
    assert "'e1'" in chunks[0].content_tsv


# --- Publishing ---------------------------------------------------------------------------


def test_a_newer_version_takes_the_place_of_the_older(knowledge: Knowledge) -> None:
    first = _published(knowledge)
    second = _next(knowledge, first)
    # Until somebody publishes the new one, the old one is found.
    assert set(_found(knowledge)) == {first["version_id"]}
    (listed,) = [
        one
        for one in knowledge.http(ADMIN, f"{PATH}?status=published").json()["items"]
        if one["id"] == first["document_id"]
    ]
    assert [one["status"] for one in listed["versions"]] == ["checked", "published"]

    assert _publish(knowledge, second).status_code == 200
    assert set(_found(knowledge)) == {second["version_id"]}
    assert _shown(knowledge, first)["status"] == "superseded"
    assert _count(knowledge, KnowledgeChunk, first) == 0
    assert ("knowledge.version_superseded", None) in knowledge.audit()


def test_an_older_version_can_come_back(knowledge: Knowledge) -> None:
    first = _published(knowledge)
    second = _next(knowledge, first)
    _publish(knowledge, second)
    assert _shown(knowledge, first)["allowed_actions"] == ["prepare", "revoke"]
    asked = len(knowledge.reader.pages)

    assert knowledge.http(ADMIN, _path(first, "/prepare"), {}).status_code == 202
    knowledge.work_until_done()
    # Its pages were kept.
    assert len(knowledge.reader.pages) == asked
    assert _publish(knowledge, first).status_code == 200
    assert set(_found(knowledge)) == {first["version_id"]}
    assert _shown(knowledge, second)["status"] == "superseded"


def test_what_is_not_ready_cannot_be_published(knowledge: Knowledge) -> None:
    ids = knowledge.upload()
    assert error_code(_publish(knowledge, ids)) == (409, "INVALID_STATE_TRANSITION")
    ids = _checked(knowledge)
    assert error_code(_publish(knowledge, ids)) == (409, "INVALID_STATE_TRANSITION")
    assert _found(knowledge) == {}


def test_two_admins_publish_at_the_same_moment(knowledge: Knowledge) -> None:
    first = _ready(knowledge)
    second = _next(knowledge, first)
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda ids: _publish(knowledge, ids), (first, second)))
    assert [answer.status_code for answer in answers] == [200, 200]
    assert len(_found(knowledge)) == 1
    states = sorted(one["status"] for one in knowledge.document(first)["versions"])
    assert states == ["published", "superseded"]


# --- Text that was not read well ----------------------------------------------------------


def test_one_bad_page_does_not_lose_the_others(knowledge: Knowledge) -> None:
    knowledge.reader.broken = {4}
    knowledge.reader.texts = {7: "\ue011\ue012" * 60 + " F1", 8: ""}
    ids = _ready(knowledge)
    shown = _shown(knowledge, ids)
    assert shown["warnings"] == ["pages_not_read", "unreadable_signs"]
    page = knowledge.http(ADMIN, _path(ids, "/text?page=4")).json()
    assert (page["text"], page["problem"]) == (None, "not_read")
    assert page["pages_not_read"] == [4]
    assert page["pages_with_unreadable_signs"] == [7]
    assert page["pages_without_text"] == [8]

    refused = _publish(knowledge, ids)
    assert error_code(refused) == (409, "WARNINGS_NOT_ACCEPTED")
    assert refused.json()["error"]["details"]["warnings"] == shown["warnings"]
    assert _found(knowledge) == {}

    # The next preparation tries this page again, and only this one.
    knowledge.reader.broken = set()
    knowledge.reader.asked = []
    knowledge.http(ADMIN, _path(ids, "/prepare"), {})
    knowledge.work_until_done()
    assert knowledge.reader.pages == [4]
    assert _shown(knowledge, ids)["warnings"] == ["unreadable_signs"]
    assert _publish(knowledge, ids, accept=True).status_code == 200


def _no_text(knowledge: Knowledge) -> None:
    knowledge.reader.texts = {number: "" for number in range(1, 8)}


def _too_many_bad_pages(knowledge: Knowledge) -> None:
    knowledge.inspector.answer = 60
    knowledge.reader.broken = set(range(1, 61))


def _no_model(knowledge: Knowledge) -> None:
    knowledge.services = replace(knowledge.services, embedder=NoEmbedder())


@pytest.mark.parametrize(
    ("break_it", "problem"),
    [
        (_no_text, "no_text"),
        (_too_many_bad_pages, "reading_failed"),
        (_no_model, "embedder_unavailable"),
    ],
)
def test_a_preparation_that_does_not_work_says_why(
    knowledge: Knowledge, break_it: Callable[[Knowledge], None], problem: str
) -> None:
    break_it(knowledge)
    ids = knowledge.upload()
    knowledge.work_until_done()
    shown = _shown(knowledge, ids)
    assert (shown["operation"]["status"], shown["operation"]["problem"]) == ("failed", problem)
    assert (shown["status"], shown["is_ready"]) == ("checked", False)
    assert shown["allowed_actions"] == ["prepare", "revoke"]
    assert _count(knowledge, KnowledgePage, ids) <= max(12, MOST_UNREAD_PAGES + 1)


def test_without_its_file_nothing_is_prepared(knowledge: Knowledge) -> None:
    ids = _checked(knowledge)
    knowledge.services.storage.delete(knowledge.version(ids).storage_key)
    knowledge.work_until_done()
    assert _shown(knowledge, ids)["operation"]["problem"] == "file_missing"


# --- Long documents, and workers that die -------------------------------------------------


def test_a_long_document_takes_several_tasks(knowledge: Knowledge) -> None:
    knowledge.inspector.answer = 45
    ids = _checked(knowledge)
    job = PrepareDocument(
        unit_of_work_factory(knowledge.session_factory),
        knowledge.services.storage,
        knowledge.reader,
        split_document,
        knowledge.embedder,
        work_folder=knowledge.services.work_folder,
        work_time=timedelta(0),
    )
    seen = []
    for _ in range(20):
        envelope = _envelope(knowledge, ids)
        job.execute(envelope.event_id, envelope.organization_id, envelope.record_id)
        shown = _shown(knowledge, ids)["operation"]
        seen.append((shown["stage"], shown["done"]))
        assert _job(knowledge, ids).claimed_by is None
        if shown["status"] == "succeeded":
            break
    assert seen[:4] == [("extracting", n) for n in (10, 20, 30, 40)]
    assert seen[-1] == ("embedding", 45)
    assert knowledge.reader.pages == list(range(1, 46))
    assert _count(knowledge, KnowledgeChunk, ids) == len(knowledge.embedder.texts) == 45


@pytest.mark.parametrize("where", ["reading", "embedding"])
def test_the_next_worker_goes_on_after_a_crash(knowledge: Knowledge, where: str) -> None:
    knowledge.inspector.answer = 45
    if where == "reading":
        knowledge.reader.dies_at = 25
    else:
        knowledge.embedder.dies_after = 32
    ids = _checked(knowledge)
    envelope = _envelope(knowledge, ids)
    with pytest.raises(SystemExit):
        prepare_document(knowledge.services, envelope)
    assert _shown(knowledge, ids)["operation"]["status"] == "processing"
    assert error_code(_publish(knowledge, ids)) == (409, "INVALID_STATE_TRANSITION")

    knowledge.reader.dies_at = knowledge.embedder.dies_after = None
    _after_the_claim(knowledge, ids)
    # The queue brings the same message again, even twice.
    for _ in range(2):
        prepare_document(knowledge.services, envelope)
    assert _shown(knowledge, ids)["is_ready"]
    # Nothing was done twice, and nothing is there twice.
    assert knowledge.reader.pages == list(range(1, 46))
    assert len(knowledge.embedder.texts) == 45
    assert _count(knowledge, KnowledgeChunk, ids) == 45


def test_a_crash_during_a_new_preparation_leaves_what_is_published(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    before = _found(knowledge)
    knowledge.embedder.dies_after = 0
    assert _change(knowledge, ids, title="Another title").status_code == 200
    with pytest.raises(SystemExit):
        prepare_document(knowledge.services, _envelope(knowledge, ids))
    assert _count(knowledge, KnowledgeChunk, ids) == 24
    assert _found(knowledge) == before

    knowledge.embedder.dies_after = None
    _after_the_claim(knowledge, ids)
    knowledge.work_until_done()
    after = _found(knowledge)[ids["version_id"]]
    assert len(after) == _count(knowledge, KnowledgeChunk, ids) == 12
    assert all(text.startswith("[Another title") for text in after)


def test_a_worker_saves_nothing_after_a_revocation(knowledge: Knowledge) -> None:
    ids = _checked(knowledge)
    read = knowledge.reader.read

    def slow(*arguments: Any) -> Any:
        assert _revoke(knowledge, ids).status_code == 200
        return read(*arguments)

    knowledge.reader.read = slow  # type: ignore[assignment, method-assign]
    prepare_document(knowledge.services, _envelope(knowledge, ids))
    shown = _shown(knowledge, ids)
    assert (shown["status"], shown["is_ready"]) == ("revoked", False)
    assert shown["operation"]["problem"] == "cancelled"
    assert _count(knowledge, KnowledgePage, ids) == 0


# --- Preparing again ----------------------------------------------------------------------


def test_preparing_again_makes_no_duplicates_and_embeds_nothing(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    before, embedded = _found(knowledge), len(knowledge.embedder.texts)
    same = key()
    first = knowledge.http(ADMIN, _path(ids, "/prepare"), {}, key=same)
    assert knowledge.http(ADMIN, _path(ids, "/prepare"), {}, key=same).json() == first.json()
    assert error_code(knowledge.http(ADMIN, _path(ids, "/prepare"), {})) == (
        409,
        "INVALID_STATE_TRANSITION",
    )
    knowledge.work_until_done()
    assert _found(knowledge) == before
    assert len(knowledge.embedder.texts) == embedded
    assert _count(knowledge, KnowledgeChunk, ids) == 12


def test_another_model_embeds_everything_again(knowledge: Knowledge) -> None:
    ids, other = _published(knowledge), _ready(knowledge)
    new = CountingEmbedder("another")
    knowledge.services = replace(knowledge.services, embedder=new)
    command = PrepareForNewModel(
        SqlKnowledgeDirectory(knowledge.session_factory),
        unit_of_work_factory(knowledge.session_factory),
    )
    command.execute("another")
    # Nobody asks a second time while it waits, and only what is published counts.
    assert _shown(knowledge, ids)["operation"]["status"] == "queued"
    assert _shown(knowledge, other)["operation"]["status"] == "succeeded"
    waiting = _shown(knowledge, ids)["operation"]["id"]
    command.execute("another")
    assert _shown(knowledge, ids)["operation"]["id"] == waiting
    knowledge.work_until_done()

    assert len(new.texts) == 12
    with knowledge.session_factory() as session:
        models = session.scalars(
            select(KnowledgeChunk.embedding_model).where(
                KnowledgeChunk.document_version_id == UUID(ids["version_id"])
            )
        ).all()
    assert models == ["another"] * 12


# --- Details ------------------------------------------------------------------------------


def test_new_details_of_a_published_document(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    done = _shown(knowledge, ids)["operation"]["id"]
    changed = _change(knowledge, ids, audience="customer", publisher=None, language="de")
    shown = changed.json()
    assert (shown["audience"], shown["publisher"], shown["language"]) == ("customer", None, "de")
    # They are not part of the text, so there is nothing to do.
    assert _shown(knowledge, ids)["operation"]["id"] == done

    equipment = [{"manufacturer": "Acme", "model": "P-9"}]
    assert _change(knowledge, ids, equipment=equipment).json()["equipment"] == equipment
    assert _shown(knowledge, ids)["operation"]["id"] != done
    # Another change while a worker has not started: one job, with the last title.
    _change(knowledge, ids, title="New title")
    knowledge.work_until_done()
    assert all(text.startswith("[New title (P-9)") for text in _found(knowledge)[ids["version_id"]])
    assert len(knowledge.embedder.texts) == 24


def test_a_change_that_changes_nothing(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    before = knowledge.document(ids)
    assert _change(knowledge, ids, title=DETAILS["title"]).json() == before
    assert "knowledge.document_changed" not in [action for action, _ in knowledge.audit()]


def test_nobody_overwrites_the_change_of_another(knowledge: Knowledge) -> None:
    ids = knowledge.upload()
    assert _change(knowledge, ids, title="First").status_code == 200
    path = f"{PATH}/{ids['document_id']}"
    late = knowledge.http(ADMIN, path, {"expected_version": 1, "title": "Late"}, method="PATCH")
    assert error_code(late) == (409, "STALE_VERSION")
    for wrong in ({"title": None}, {"organization_id": "x"}, {"title": " "}):
        assert _change(knowledge, ids, **wrong).status_code in (400, 422)
    # The check goes on, and its preparation takes the new title.
    knowledge.work_until_done()
    assert knowledge.embedder.texts[0].startswith("[First")


# --- Revoking -----------------------------------------------------------------------------


def test_what_is_revoked_is_gone_at_once(knowledge: Knowledge) -> None:
    content = pdf()
    ids = _published(knowledge, content=content)
    assert error_code(knowledge.http(ADMIN, _path(ids, "/revoke"), {"reason": " "}))[0] == 422
    same = key()
    assert [_revoke(knowledge, ids, key=same).status_code for _ in range(2)] == [200, 200]
    assert _found(knowledge) == {}
    assert _count(knowledge, KnowledgeChunk, ids) == 0
    shown = _shown(knowledge, ids)
    assert (shown["status"], shown["revoke_reason"]) == ("revoked", "It is wrong.")
    # For good, but the file is still there.
    assert shown["allowed_actions"] == ["delete_file"]
    assert knowledge.files() == {ids["version_id"]}
    assert error_code(knowledge.send(content)) == (409, "DUPLICATE_DOCUMENT")

    for _ in range(2):
        assert knowledge.http(ADMIN, _path(ids, "/file"), method="DELETE").status_code == 204
    assert knowledge.files() == set()
    assert _count(knowledge, KnowledgePage, ids) == 0
    assert _shown(knowledge, ids)["file_deleted"] is True
    assert error_code(knowledge.http(ADMIN, _path(ids, "/text"))) == (404, "NOT_FOUND")
    knowledge.upload(content)


def test_only_the_file_of_a_revoked_version_is_deleted(knowledge: Knowledge) -> None:
    ids = _published(knowledge)
    refused = knowledge.http(ADMIN, _path(ids, "/file"), method="DELETE")
    assert error_code(refused) == (409, "INVALID_STATE_TRANSITION")
    assert knowledge.files() == {ids["version_id"]}


# --- Who may do it ------------------------------------------------------------------------

_CALLS: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", "/publish", {}),
    ("POST", "/prepare", {}),
    ("POST", "/revoke", {"reason": "x"}),
    ("GET", "/text", None),
    ("DELETE", "/file", None),
]


@pytest.mark.parametrize(("method", "action", "body"), _CALLS)
def test_only_admins_of_the_organization(
    knowledge: Knowledge,
    org_b: World,
    method: str,
    action: str,
    body: dict[str, Any] | None,
) -> None:
    ids = _ready(knowledge)
    path = _path(ids, action)
    for role in (Role.TECHNICIAN, Role.CUSTOMER):
        refused = knowledge.http(role, path, body, method=method)
        assert error_code(refused) == (403, "PERMISSION_DENIED")
    elsewhere = Http(knowledge.http.app, org_b)
    assert error_code(elsewhere(ADMIN, path, body, method=method)) == (404, "NOT_FOUND")
    # A version belongs to its document.
    mixed = _path({**ids, "document_id": _ready(knowledge)["document_id"]}, action)
    assert error_code(knowledge.http(ADMIN, mixed, body, method=method)) == (404, "NOT_FOUND")


def test_details_are_only_for_admins_of_the_organization(
    knowledge: Knowledge, org_b: World
) -> None:
    ids = knowledge.upload()
    path, body = f"{PATH}/{ids['document_id']}", {"expected_version": 1, "title": "x"}
    for role in (Role.TECHNICIAN, Role.CUSTOMER):
        refused = knowledge.http(role, path, body, method="PATCH")
        assert error_code(refused) == (403, "PERMISSION_DENIED")
    elsewhere = Http(knowledge.http.app, org_b)
    assert error_code(elsewhere(ADMIN, path, body, method="PATCH")) == (404, "NOT_FOUND")


def test_the_same_text_in_two_organizations_stays_apart(knowledge: Knowledge, org_b: World) -> None:
    ids = _published(knowledge)
    elsewhere = replace(knowledge, http=Http(knowledge.http.app, org_b))
    other = _published(elsewhere)
    assert set(_found(knowledge)) == {ids["version_id"]}
    assert set(_found(elsewhere)) == {other["version_id"]}
