"""The registry of documents: the upload, the checks by a worker, and what admins see."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.api.middleware.body_limit import DOCUMENT_PATHS, MAX_DOCUMENT_BODY_BYTES
from app.application.knowledge.background import CLAIM_TIME
from app.application.knowledge.checks import CLEANED_NAME, CheckFailedError, FileRefusedError
from app.application.knowledge.documents import Page
from app.application.knowledge.events import CHECK_DOCUMENT_EVENT
from app.application.knowledge.search import KnowledgeSearch
from app.application.knowledge.working import MAX_ATTEMPTS
from app.application.scanning import FileLockedError
from app.config import Settings
from app.domain.knowledge.documents import (
    MAX_FILE_BYTES,
    OPEN_JOBS,
    JobProblem,
    JobStatus,
    Refusal,
)
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import (
    AuditEvent,
    IngestionJob,
    KnowledgeDocVersion,
    OutboxEvent,
)
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.knowledge.embedders import FakeEmbedder
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.infrastructure.scanners import FAKE_VIRUS, FakeScanner, NoScanner
from app.workers.jobs import (
    Envelope,
    Services,
    check_document,
    delete_rejected_documents,
    direct_handlers,
    resume_document_checks,
)
from tests.clerk import claims, sign
from tests.integration.signin import KEY, FakeClerk, call, error_code
from tests.integration.test_intake import Http, http, key
from tests.integration.world import World
from tests.pdfs import pdf

__all__ = ["http"]

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
ADMIN = Role.ADMIN
PATH = "/knowledge/documents"
DETAILS: dict[str, Any] = {
    "title": "Pump P-1, service manual",
    "doc_type": "manual",
    "publisher": "Acme",
    "revision": "Rev. A",
    "equipment": [{"manufacturer": "Acme", "model": "P-1"}],
}


class Inspector:
    """Most tests are not about the PDF itself, and a process takes a second."""

    def __init__(self) -> None:
        self.answer: int | Exception = 12
        self.calls = 0
        self.cleans = False

    def inspect(self, path: Path) -> int:
        self.calls += 1
        assert path.read_bytes().startswith(b"%PDF-")
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.cleans:
            path.with_name(CLEANED_NAME).write_bytes(path.read_bytes())
        return self.answer


class Reader:
    """Pages that are easy to tell apart, and what goes wrong with some of them."""

    def __init__(self) -> None:
        self.asked: list[list[int]] = []
        self.broken: set[int] = set()
        self.texts: dict[int, str] = {}
        self.dies_at: int | None = None

    def read(self, path: Path, numbers: Sequence[int]) -> tuple[Page, ...]:
        if self.dies_at in numbers:
            # As if the process had ended: nothing is saved after this.
            raise SystemExit
        self.asked.append(list(numbers))
        if self.broken & set(numbers):
            raise CheckFailedError(JobProblem.LIMIT_REACHED)
        return tuple(Page(n, self.texts.get(n, page_text(n))) for n in numbers)

    @property
    def pages(self) -> list[int]:
        return [number for numbers in self.asked for number in numbers]


def page_text(number: int) -> str:
    return f"# Part {number}\n\nThe pump shows code E{number}. Check the valve V-{number} first."


class CountingEmbedder(FakeEmbedder):
    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self.texts: list[str] = []
        self.dies_after: int | None = None

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        if self.dies_after is not None and len(self.texts) >= self.dies_after:
            raise SystemExit
        self.texts += texts
        return super().embed_passages(texts)


@dataclass
class Knowledge:
    http: Http
    session_factory: Factory
    services: Services
    inspector: Inspector
    reader: Reader = field(default_factory=Reader)
    embedder: CountingEmbedder = field(default_factory=CountingEmbedder)

    @property
    def world(self) -> World:
        return self.http.world

    def send(
        self,
        content: bytes | None = None,
        details: Any = None,
        *,
        path: str = PATH,
        role: Role = ADMIN,
        name: str = "manual.pdf",
        headers: dict[str, str] | None = None,
    ) -> Any:
        details = DETAILS if details is None else details
        return call(
            self.http.app,
            self.world.clerk[role],
            f"/api/v1{path}",
            method="POST",
            data={"details": details if isinstance(details, str) else json.dumps(details)},
            files={"file": (name, pdf() if content is None else content, "application/pdf")},
            headers={"Idempotency-Key": key()} if headers is None else headers,
        )

    def upload(self, content: bytes | None = None, **options: Any) -> dict[str, str]:
        response = self.send(content, **options)
        assert response.status_code == 201, response.json()
        uploaded: dict[str, str] = response.json()
        return uploaded

    def work(self) -> None:
        """Everything that is due now, as the dispatcher and the workers do it."""
        OutboxDispatcher(
            self.session_factory, direct_handlers(self.services), self.world.organization_id
        ).run_once()

    def work_until_done(self) -> None:
        """Also what these jobs have asked for."""
        for _ in range(20):
            self.work()
            with self.session_factory() as session:
                if not session.scalar(
                    select(func.count())
                    .select_from(IngestionJob)
                    .where(
                        IngestionJob.organization_id == self.world.organization_id,
                        IngestionJob.status.in_(OPEN_JOBS),
                    )
                ):
                    return
        raise AssertionError("a job never ends")

    def with_scanner(self, scanner: Any) -> None:
        self.services = replace(self.services, scanner=scanner)

    def operation(self, uploaded: dict[str, str]) -> dict[str, Any]:
        found: dict[str, Any] = self.http(ADMIN, f"/operations/{uploaded['operation_id']}").json()
        return found

    def state(self, uploaded: dict[str, str]) -> tuple[Any, ...]:
        shown = self.operation(uploaded)
        return tuple(shown[name] for name in ("status", "result", "refusal", "problem"))

    def document(self, uploaded: dict[str, str]) -> dict[str, Any]:
        found: dict[str, Any] = self.http(ADMIN, f"{PATH}/{uploaded['document_id']}").json()
        return found

    def titles(self, query: str = "") -> list[str]:
        items = self.http(ADMIN, f"{PATH}?limit=100&{query}").json()["items"]
        return [item["title"] for item in items]

    def again(self, uploaded: dict[str, str], **options: Any) -> Any:
        path = f"{PATH}/{uploaded['document_id']}/versions/{uploaded['version_id']}/check"
        return self.http(ADMIN, path, {}, **options)

    def version(self, uploaded: dict[str, str]) -> KnowledgeDocVersion:
        with self.session_factory() as session:
            return session.get_one(KnowledgeDocVersion, UUID(uploaded["version_id"]))

    def job(self, uploaded: dict[str, str]) -> IngestionJob:
        with self.session_factory() as session:
            return session.get_one(IngestionJob, UUID(uploaded["operation_id"]))

    def change_job(self, uploaded: dict[str, str], **values: Any) -> None:
        with self.session_factory.begin() as session:
            session.execute(
                update(IngestionJob)
                .where(IngestionJob.id == UUID(uploaded["operation_id"]))
                .values(**values)
            )

    def events(self, uploaded: dict[str, str]) -> list[OutboxEvent]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(OutboxEvent)
                    .where(OutboxEvent.aggregate_id == UUID(uploaded["operation_id"]))
                    .order_by(OutboxEvent.created_at)
                )
            )

    def envelope(self, uploaded: dict[str, str]) -> Envelope:
        return Envelope(
            event_id=self.events(uploaded)[-1].id,
            organization_id=self.world.organization_id,
            record_id=UUID(uploaded["operation_id"]),
            attempt=1,
        )

    def files(self) -> set[str]:
        folder: Path = self.http.app.state.settings.storage_folder
        return {path.stem for path in folder.glob(f"knowledge/{self.world.organization_id}/*")}

    def audit(self) -> list[tuple[str, str | None]]:
        with self.session_factory() as session:
            rows = session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.organization_id == self.world.organization_id,
                    AuditEvent.action.startswith("knowledge."),
                )
                .order_by(AuditEvent.created_at)
            )
            return [(row.action, row.reason) for row in rows]


@pytest.fixture
def knowledge(
    http: Http, clerk: FakeClerk, session_factory: Factory, db_settings: Settings
) -> Knowledge:
    services = Services.build(db_settings, session_factory=session_factory, provider=clerk)
    inspector = Inspector()
    found = Knowledge(http, session_factory, services, inspector)
    http.app.state.knowledge = KnowledgeSearch(
        unit_of_work_factory(session_factory), found.embedder
    )
    found.services = replace(
        services,
        scanner=FakeScanner(),
        inspector=inspector,
        reader=found.reader,
        embedder=found.embedder,
    )
    return found


# --- The whole way ------------------------------------------------------------------------


def test_from_the_upload_to_a_checked_file(knowledge: Knowledge, db_settings: Settings) -> None:
    """With the real process that opens the PDF."""
    real = Services.build(
        db_settings, session_factory=knowledge.session_factory, provider=FakeClerk()
    )
    knowledge.services = replace(real, scanner=FakeScanner(), embedder=FakeEmbedder())

    uploaded = knowledge.upload(pdf(3), name="C:\\manuals\\pump.pdf")
    assert knowledge.state(uploaded) == ("queued", "quarantined", None, None)

    knowledge.work()

    assert knowledge.state(uploaded) == ("succeeded", "checked", None, None)
    shown = knowledge.document(uploaded)
    assert {name: shown[name] for name in ("title", "doc_type", "audience", "language")} == {
        "title": DETAILS["title"],
        "doc_type": "manual",
        "audience": "technical",
        "language": "en",
    }
    assert shown["equipment"] == DETAILS["equipment"]
    (version,) = shown["versions"]
    assert version["file_name"] == "pump.pdf"
    assert (version["number"], version["revision"], version["page_count"]) == (1, "Rev. A", 3)
    assert version["allowed_actions"] == ["publish", "prepare", "revoke"]
    assert knowledge.files() == {uploaded["version_id"], f"{uploaded['version_id']}-open"}
    # No copy is left.
    assert not list(real.work_folder.iterdir())
    assert [action for action, _ in knowledge.audit()] == [
        "knowledge.document_registered",
        "knowledge.version_uploaded",
        "knowledge.version_checked",
        "knowledge.version_prepared",
    ]


def test_an_answer_never_shows_where_the_file_is(knowledge: Knowledge) -> None:
    uploaded = knowledge.upload()
    text = json.dumps([knowledge.document(uploaded), knowledge.operation(uploaded)])
    assert "storage" not in text
    assert "sha256" not in text


def test_a_newer_version_leaves_the_earlier_one(knowledge: Knowledge) -> None:
    first = knowledge.upload()
    knowledge.work()
    second = knowledge.upload(
        details={"revision": "Rev. B"}, path=f"{PATH}/{first['document_id']}/versions"
    )

    versions = knowledge.document(first)["versions"]
    assert [(v["number"], v["revision"], v["status"]) for v in versions] == [
        (2, "Rev. B", "quarantined"),
        (1, "Rev. A", "checked"),
    ]
    assert second["document_id"] == first["document_id"]
    (listed,) = [
        item
        for item in knowledge.http(ADMIN, PATH).json()["items"]
        if item["id"] == first["document_id"]
    ]
    assert [version["number"] for version in listed["versions"]] == [2]


# --- The checks ---------------------------------------------------------------------------


def test_a_virus_is_refused_and_its_file_deleted(knowledge: Knowledge) -> None:
    content = pdf() + FAKE_VIRUS
    uploaded = knowledge.upload(content)
    knowledge.work()

    assert knowledge.state(uploaded) == ("succeeded", "rejected", "virus", None)
    # Nothing else opened it.
    assert knowledge.inspector.calls == 0
    assert knowledge.files() == set()
    assert knowledge.version(uploaded).file_deleted_at is not None
    assert knowledge.audit()[-1] == ("knowledge.version_rejected", "virus")
    assert error_code(knowledge.again(uploaded)) == (409, "INVALID_STATE_TRANSITION")
    # After a refusal the same file may come again.
    knowledge.upload(content)


@pytest.mark.parametrize("refusal", [Refusal.PASSWORD, Refusal.NO_TEXT, Refusal.TOO_MANY_PAGES])
def test_a_bad_pdf_is_refused_with_its_reason(knowledge: Knowledge, refusal: Refusal) -> None:
    knowledge.inspector.answer = FileRefusedError(refusal)
    uploaded = knowledge.upload()
    knowledge.work()
    assert knowledge.state(uploaded) == ("succeeded", "rejected", refusal.value, None)
    assert knowledge.files() == set()


def test_a_file_that_the_scanner_cannot_look_into_is_refused(knowledge: Knowledge) -> None:
    class Locked:
        def scan(self, path: Path) -> None:
            raise FileLockedError

    knowledge.with_scanner(Locked())
    uploaded = knowledge.upload()
    knowledge.work()
    assert knowledge.state(uploaded) == ("succeeded", "rejected", "password", None)
    assert knowledge.inspector.calls == 0


def test_without_a_scanner_the_file_waits_and_can_be_checked_later(knowledge: Knowledge) -> None:
    knowledge.with_scanner(NoScanner())
    uploaded = knowledge.upload()
    assert error_code(knowledge.again(uploaded)) == (409, "INVALID_STATE_TRANSITION")
    knowledge.work()

    assert knowledge.state(uploaded) == ("failed", "quarantined", None, "scanner_unavailable")
    assert knowledge.inspector.calls == 0
    assert knowledge.files() == {uploaded["version_id"]}
    (version,) = knowledge.document(uploaded)["versions"]
    assert version["allowed_actions"] == ["check_again"]

    knowledge.with_scanner(FakeScanner())
    same = key()
    second = knowledge.again(uploaded, key=same)
    assert second.status_code == 202
    assert knowledge.again(uploaded, key=same).json() == second.json()
    assert second.json()["operation_id"] != uploaded["operation_id"]
    knowledge.work()

    assert knowledge.state(second.json()) == ("succeeded", "checked", None, None)
    (version,) = knowledge.document(uploaded)["versions"]
    assert version["operation"]["type"] == "document_preparation"


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (CheckFailedError(JobProblem.LIMIT_REACHED), "limit_reached"),
        (RuntimeError("a bug"), "unexpected"),
    ],
)
def test_a_check_that_does_not_work_is_no_yes(
    knowledge: Knowledge, answer: Exception, problem: str
) -> None:
    knowledge.inspector.answer = answer
    uploaded = knowledge.upload()
    knowledge.work()
    assert knowledge.state(uploaded) == ("failed", "quarantined", None, problem)


def test_a_file_that_was_taken_away_is_refused(knowledge: Knowledge) -> None:
    uploaded = knowledge.upload()
    knowledge.services.storage.delete(knowledge.version(uploaded).storage_key)
    knowledge.work()
    assert knowledge.state(uploaded) == ("succeeded", "rejected", "file_missing", None)


# --- Workers ------------------------------------------------------------------------------


def test_a_message_that_comes_twice_does_nothing_twice(knowledge: Knowledge) -> None:
    uploaded = knowledge.upload()
    envelope = knowledge.envelope(uploaded)
    for _ in range(2):
        check_document(knowledge.services, envelope)
    assert knowledge.inspector.calls == 1
    assert knowledge.job(uploaded).attempts == 1


def test_a_worker_that_dies_is_followed_by_another(knowledge: Knowledge) -> None:
    uploaded = knowledge.upload()
    envelope = knowledge.envelope(uploaded)

    def die(*args: Any) -> int:
        # As if the process had ended: nothing is saved after this.
        raise SystemExit

    knowledge.inspector.inspect = die  # type: ignore[assignment, method-assign]
    with pytest.raises(SystemExit):
        check_document(knowledge.services, envelope)
    del knowledge.inspector.inspect
    assert knowledge.job(uploaded).status is JobStatus.PROCESSING

    # The message comes again while the claim still counts: a later event looks once more.
    check_document(knowledge.services, envelope)
    assert knowledge.inspector.calls == 0
    assert len(knowledge.events(uploaded)) == 2
    long_ago = datetime.now(UTC) - timedelta(seconds=1)
    knowledge.change_job(uploaded, claimed_until=long_ago)
    check_document(knowledge.services, knowledge.envelope(uploaded))
    assert knowledge.state(uploaded) == ("succeeded", "checked", None, None)


def test_a_worker_whose_claim_was_taken_saves_nothing(knowledge: Knowledge) -> None:
    uploaded = knowledge.upload()

    def slow(path: Path) -> int:
        knowledge.change_job(uploaded, claimed_by="another")
        return 1

    knowledge.inspector.inspect = slow  # type: ignore[method-assign]
    check_document(knowledge.services, knowledge.envelope(uploaded))
    assert knowledge.job(uploaded).status is JobStatus.PROCESSING
    assert knowledge.version(uploaded).page_count is None


def test_a_check_that_kills_every_worker_is_given_up(knowledge: Knowledge) -> None:
    uploaded = knowledge.upload()
    knowledge.change_job(uploaded, attempts=MAX_ATTEMPTS)
    knowledge.work()
    assert knowledge.state(uploaded) == ("failed", "quarantined", None, "gave_up")
    assert knowledge.inspector.calls == 0


def test_a_forgotten_check_is_asked_for_again(knowledge: Knowledge) -> None:
    uploaded, recent = knowledge.upload(), knowledge.upload()
    long_ago = datetime.now(UTC) - 3 * CLAIM_TIME
    with knowledge.session_factory.begin() as session:
        # As if the messages were lost on their way.
        session.execute(
            update(OutboxEvent)
            .where(
                OutboxEvent.organization_id == knowledge.world.organization_id,
                OutboxEvent.event_type == CHECK_DOCUMENT_EVENT,
            )
            .values(status="dispatched", dispatched_at=long_ago)
        )
    knowledge.change_job(uploaded, updated_at=long_ago)

    for _ in range(2):
        resume_document_checks(knowledge.services)
    assert [len(knowledge.events(one)) for one in (uploaded, recent)] == [2, 1]
    knowledge.work()
    assert knowledge.state(uploaded)[1] == "checked"


def test_a_rejected_file_that_was_left_is_deleted_later(
    knowledge: Knowledge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.application.knowledge.background.delete_rejected_file", lambda *_: False
    )
    uploaded = knowledge.upload(pdf() + FAKE_VIRUS)
    knowledge.work()
    monkeypatch.undo()
    assert knowledge.files() == {uploaded["version_id"]}

    delete_rejected_documents(knowledge.services)
    assert knowledge.files() == set()
    assert knowledge.version(uploaded).file_deleted_at is not None


# --- What is refused at once --------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "answer"),
    [
        (b"", (422, "VALIDATION_FAILED")),
        (b"MZ this is a program", (415, "UNSUPPORTED_MEDIA_TYPE")),
        (pdf()[:-200], (422, "VALIDATION_FAILED")),
        (b"%PDF-1.7" + bytes(MAX_FILE_BYTES), (413, "PAYLOAD_TOO_LARGE")),
    ],
    ids=["empty", "no pdf", "cut off", "too large"],
)
def test_a_wrong_file_is_refused_at_once(
    knowledge: Knowledge, content: bytes, answer: tuple[int, str]
) -> None:
    assert error_code(knowledge.send(content)) == answer
    assert knowledge.files() == set()
    assert knowledge.audit() == []


@pytest.mark.parametrize(
    "details",
    [
        "no json",
        {**DETAILS, "title": "  "},
        {**DETAILS, "doc_type": "novel"},
        {**DETAILS, "organization_id": str(uuid4())},
        {**DETAILS, "language": "English"},
        {**DETAILS, "equipment": [{"manufacturer": "Acme"}]},
        {**DETAILS, "equipment": [{"manufacturer": "A", "model": str(n)} for n in range(51)]},
    ],
)
def test_wrong_details_are_refused(knowledge: Knowledge, details: Any) -> None:
    assert knowledge.send(details=details).status_code in (400, 422)
    assert knowledge.files() == set()


def test_the_form_needs_both_parts_and_a_key(knowledge: Knowledge) -> None:
    clerk_id = knowledge.world.clerk[ADMIN]
    for part in (
        {"data": {"details": json.dumps(DETAILS)}},
        {"files": {"file": ("a.pdf", pdf(), "application/pdf")}},
    ):
        response = call(
            knowledge.http.app,
            clerk_id,
            f"/api/v1{PATH}",
            method="POST",
            headers={"Idempotency-Key": key()},
            **part,
        )
        assert response.status_code == 422, response.json()
        assert response.json()["error"]["details"]["fields"]
    assert knowledge.send(headers={}).status_code == 422


def test_a_repeated_upload_is_the_same_document(knowledge: Knowledge) -> None:
    content, headers = pdf(), {"Idempotency-Key": key()}
    first = knowledge.upload(content, headers=headers)
    assert knowledge.upload(content, headers=headers) == first
    assert knowledge.files() == {first["version_id"]}
    assert len(knowledge.events(first)) == 1
    other = knowledge.send(content, {**DETAILS, "title": "Other"}, headers=headers)
    assert error_code(other) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert knowledge.files() == {first["version_id"]}


def test_the_same_file_is_only_once_in_an_organization(knowledge: Knowledge, org_b: World) -> None:
    content = pdf()
    first, other = knowledge.upload(content), knowledge.upload()
    for path in (PATH, f"{PATH}/{other['document_id']}/versions"):
        details = DETAILS if path == PATH else {}
        refused = knowledge.send(content, details, path=path)
        assert error_code(refused) == (409, "DUPLICATE_DOCUMENT")
        assert refused.json()["error"]["details"]["document_id"] == first["document_id"]
        assert DETAILS["title"] in refused.json()["error"]["message"]
    assert knowledge.files() == {first["version_id"], other["version_id"]}
    # Another organization learns nothing about it.
    elsewhere = replace(knowledge, http=Http(knowledge.http.app, org_b))
    elsewhere.upload(content)


def test_there_is_a_limit_for_each_organization(knowledge: Knowledge) -> None:
    settings = knowledge.http.app.state.settings
    # The document of the world was uploaded in this hour too.
    knowledge.http.app.state.settings = settings.model_copy(update={"documents_per_hour": 2})
    knowledge.upload()
    assert error_code(knowledge.send()) == (429, "RATE_LIMITED")
    assert len(knowledge.files()) == 1


# --- Who may do it ------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.TECHNICIAN, Role.CUSTOMER])
def test_only_admins_see_and_add_documents(knowledge: Knowledge, role: Role) -> None:
    uploaded = knowledge.upload()
    document = f"{PATH}/{uploaded['document_id']}"
    for path in (PATH, document, f"/operations/{uploaded['operation_id']}"):
        assert error_code(knowledge.http(role, path)) == (403, "PERMISSION_DENIED")
    for path in (PATH, f"{document}/versions"):
        assert error_code(knowledge.send(path=path, role=role)) == (403, "PERMISSION_DENIED")
    check = f"{document}/versions/{uploaded['version_id']}/check"
    assert error_code(knowledge.http(role, check, {})) == (403, "PERMISSION_DENIED")


def test_a_stranger_is_refused_before_the_file_is_read(knowledge: Knowledge) -> None:
    """A body that is no form is an error only for somebody who may upload."""
    form = {"Content-Type": "multipart/form-data; boundary=x", "Idempotency-Key": key()}
    technician = knowledge.world.clerk[Role.TECHNICIAN]
    refused = {
        401: {**form},
        403: {**form, "Authorization": _token(technician)},
    }
    for status, headers in refused.items():
        with TestClient(knowledge.http.app) as client:
            response = client.post(f"/api/v1{PATH}", content=b"--x", headers=headers)
        assert response.status_code == status, response.json()
    allowed = {**form, "Authorization": _token(knowledge.world.clerk[ADMIN])}
    with TestClient(knowledge.http.app) as client:
        assert client.post(f"/api/v1{PATH}", content=b"--x", headers=allowed).status_code in (
            400,
            422,
        )


def _token(clerk_user_id: str) -> str:
    return f"Bearer {sign(KEY, claims(clerk_user_id))}"


def test_another_organization_finds_nothing(knowledge: Knowledge, org_b: World) -> None:
    uploaded = knowledge.upload()
    elsewhere = Http(knowledge.http.app, org_b)
    document = f"{PATH}/{uploaded['document_id']}"
    for path in (document, f"/operations/{uploaded['operation_id']}"):
        assert error_code(elsewhere(ADMIN, path)) == (404, "NOT_FOUND")
    check = f"{document}/versions/{uploaded['version_id']}/check"
    assert error_code(elsewhere(ADMIN, check, {})) == (404, "NOT_FOUND")
    stranger = replace(knowledge, http=elsewhere)
    assert error_code(stranger.send(details={}, path=f"{document}/versions")) == (404, "NOT_FOUND")
    assert stranger.files() == set()
    assert uploaded["document_id"] not in elsewhere(ADMIN, PATH).text


def test_a_version_belongs_to_its_document(knowledge: Knowledge) -> None:
    knowledge.with_scanner(NoScanner())
    first, second = knowledge.upload(), knowledge.upload()
    knowledge.work()
    mixed = {**first, "version_id": second["version_id"]}
    assert error_code(knowledge.again(mixed)) == (404, "NOT_FOUND")


# --- The list -----------------------------------------------------------------------------


def test_the_list_is_paged_searched_and_filtered(knowledge: Knowledge) -> None:
    parts = {**DETAILS, "title": "Fan 100%, parts", "doc_type": "parts", "audience": "customer"}
    parts["equipment"] = [{"manufacturer": "Zeta", "model": "F-9"}]
    knowledge.upload()
    knowledge.work()
    knowledge.upload(details=parts)

    both = ["Fan 100%, parts", DETAILS["title"]]
    assert knowledge.titles()[:2] == both
    assert knowledge.titles("q=f-9") == both[:1]
    assert knowledge.titles("q=100%25") == both[:1]
    assert knowledge.titles("q=nothing") == []
    assert knowledge.titles("status=checked") == both[1:]
    assert knowledge.titles("doc_type=parts") == both[:1]
    assert knowledge.titles("audience=customer") == both[:1]

    seen: list[str] = []
    cursor = ""
    while True:
        page = knowledge.http(ADMIN, f"{PATH}?limit=1{cursor}").json()
        seen += [item["title"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert seen == [*both, "Pump manual"]


def test_only_the_two_uploads_may_be_this_large(knowledge: Knowledge) -> None:
    assert MAX_DOCUMENT_BODY_BYTES > MAX_FILE_BYTES
    allowed = [
        path
        for path in knowledge.http.app.openapi()["paths"]
        if DOCUMENT_PATHS.fullmatch(re.sub(r"{\w+}", "x", path))
    ]
    assert allowed == [f"/api/v1{PATH}", f"/api/v1{PATH}/{{document_id}}/versions"]
