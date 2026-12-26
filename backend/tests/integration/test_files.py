"""Photos and files: upload, who sees what, forms that use them, limits, and the cleanup
(ADR 0008, decisions 15 to 18). Every image here is made by the test."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx2 import Response
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.resolution import ConfirmResolution, ReopenComplaint
from app.application.evidence.cleanup import DiscardUnusedFiles
from app.application.evidence.read import ListComplaintFiles
from app.application.evidence.upload import FileUpload, UploadComplaintFile, preview_key
from app.application.files import FileMissingError
from app.application.information_requests.answer import SubmitInformationResponse
from app.application.work_orders.technician import SubmitCompletion
from app.common.exceptions import (
    InvalidInputError,
    NotFoundError,
    ServiceUnavailableError,
    StaleVersionError,
)
from app.config import Settings
from app.domain.complaints.enums import ComplaintStatus
from app.domain.evidence.enums import EvidenceStatus, FileUse
from app.domain.evidence.rules import FILES_PER_COMPLAINT, MAX_FILE_BYTES
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import CompletionOutcome
from app.infrastructure.database.models import (
    ApprovalRequest,
    AuditEvent,
    ComplaintNote,
    CompletionSubmission,
    EvidenceItem,
    InformationResponse,
)
from app.infrastructure.repositories.evidence import SqlEvidenceDirectory
from app.infrastructure.storage.local import LocalFileStorage
from tests.images import leaks, opened, pdf, photo
from tests.integration.signin import call, error_code
from tests.integration.test_closing import Closing
from tests.integration.test_endpoints import _second_customer
from tests.integration.test_intake import key, make_intake
from tests.integration.test_work import INCOMPLETE
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus


class Files:
    """Uploads and reads over HTTP, as the screens do. The forms run their use cases."""

    def __init__(self, app: FastAPI, closing: Closing) -> None:
        self.app = app
        self.closing = closing
        self.world = closing.world
        self.uow = closing.uow
        self.session_factory = closing.session_factory

    def clerk(self, who: Role | str) -> str:
        return self.world.clerk[who] if isinstance(who, Role) else who

    def upload(
        self,
        who: Role | str,
        path: str,
        content: bytes | None = None,
        *,
        name: str = "pump.jpg",
        draft: bool = False,
        description: str | None = None,
        **options: Any,
    ) -> Response:
        data = {"draft": "true" if draft else "false"}
        if description is not None:
            data["description"] = description
        headers = options.get("headers", {"Idempotency-Key": options.get("key", key())})
        return call(
            self.app,
            self.clerk(who),
            f"/api/v1{path}",
            method="POST",
            data=data,
            files={"file": (name, photo() if content is None else content, "image/jpeg")},
            headers=headers,
            organization_id=options.get("organization_id"),
        )

    def to_complaint(self, complaint_id: UUID, **options: Any) -> Response:
        return self.upload(Role.CUSTOMER, f"/complaints/{complaint_id}/files", **options)

    def to_job(self, complaint_id: UUID, **options: Any) -> Response:
        order = self.closing.order(complaint_id).id
        return self.upload(Role.TECHNICIAN, f"/work-orders/{order}/files", **options)

    def draft(self, complaint_id: UUID, *, job: bool = False, **options: Any) -> UUID:
        sent = (self.to_job if job else self.to_complaint)(complaint_id, draft=True, **options)
        assert sent.status_code == 201, sent.json()
        return UUID(sent.json()["id"])

    def listed(self, who: Role | str, complaint_id: UUID) -> Response:
        return call(self.app, self.clerk(who), f"/api/v1/complaints/{complaint_id}/files")

    def names(self, who: Role | str, complaint_id: UUID) -> list[tuple[str, str | None]]:
        response = self.listed(who, complaint_id)
        assert response.status_code == 200, response.json()
        return [(item["file_name"], item["used_for"]) for item in response.json()["items"]]

    def content(self, who: Role | str, file_id: str, *, preview: bool = False) -> Response:
        query = "?preview=true" if preview else ""
        return call(self.app, self.clerk(who), f"/api/v1/files/{file_id}/content{query}")

    def row(self, file_id: UUID | str) -> EvidenceItem:
        with self.session_factory() as session:
            return session.get_one(EvidenceItem, UUID(str(file_id)))

    def rows(self) -> list[EvidenceItem]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(EvidenceItem)
                    .where(EvidenceItem.organization_id == self.world.organization_id)
                    # The one of the World.
                    .where(EvidenceItem.id != self.world.ids[EvidenceItem])
                    .order_by(EvidenceItem.created_at)
                )
            )


@pytest.fixture
def closing(session_factory: Factory, org_a: World) -> Closing:
    return Closing(make_intake(session_factory, org_a))


@pytest.fixture
def files(signed_in_app: FastAPI, closing: Closing) -> Files:
    return Files(signed_in_app, closing)


@pytest.fixture
def storage(db_settings: Settings) -> LocalFileStorage:
    return LocalFileStorage(db_settings.storage_folder)


# --- Upload and download ------------------------------------------------------------------


def test_a_customer_adds_a_photo_and_gets_back_a_clean_copy(
    files: Files, storage: LocalFileStorage
) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    original = photo(turned=True)

    sent = files.to_complaint(
        complaint_id, content=original, name="IMG 0001 Küche.jpg", description=" The leak "
    )

    assert sent.status_code == 201, sent.json()
    item = sent.json()
    assert {name: item[name] for name in ("type", "content_type", "file_name", "by")} == {
        "type": "photo",
        "content_type": "image/jpeg",
        "file_name": "IMG 0001 Küche.jpg",
        "by": "customer",
    }
    assert (item["description"], item["used_for"], item["used_by_id"]) == (
        "The leak",
        "complaint",
        str(complaint_id),
    )
    assert item["has_preview"] is True
    row = files.row(item["id"])
    assert row.status is EvidenceStatus.AVAILABLE
    assert row.storage_key == f"evidence/{files.world.organization_id}/{item['id']}.jpg"
    assert not leaks(storage.read(row.storage_key))

    for who in (Role.CUSTOMER, Role.ADMIN):
        assert files.names(who, complaint_id) == [("IMG 0001 Küche.jpg", "complaint")]
        download = files.content(who, item["id"])
        assert download.status_code == 200
        assert download.headers["content-type"] == "image/jpeg"
        assert download.headers["content-disposition"] == (
            'attachment; filename="IMG 0001 Kuche.jpg";'
            " filename*=UTF-8''IMG%200001%20K%C3%BCche.jpg"
        )
        assert download.headers["x-content-type-options"] == "nosniff"
        assert download.headers["content-security-policy"] == "sandbox; default-src 'none'"
        assert download.headers["cache-control"] == "private, no-store"
        assert not leaks(download.content)
        assert opened(download.content).size == (200, 300)
        preview = files.content(who, item["id"], preview=True)
        assert preview.headers["content-type"] == "image/jpeg"
        assert opened(preview.content).size == (200, 300)

    with files.session_factory() as session:
        audit = session.scalars(
            select(AuditEvent)
            .where(AuditEvent.action == "evidence.uploaded")
            .where(AuditEvent.resource_id == UUID(item["id"]))
        ).one()
    assert audit.changes is not None
    assert "Küche" not in str(audit.changes)


def test_a_pdf_is_only_ever_a_download(files: Files) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)

    sent = files.to_complaint(complaint_id, content=pdf(), name="invoice.exe")

    assert sent.status_code == 201, sent.json()
    assert (sent.json()["type"], sent.json()["has_preview"]) == ("document", False)
    # Nobody opens it before the virus scan (test_file_checks.py).
    with files.session_factory.begin() as session:
        session.get_one(EvidenceItem, UUID(sent.json()["id"])).status = EvidenceStatus.AVAILABLE
    download = files.content(Role.ADMIN, sent.json()["id"])
    assert download.headers["content-type"] == "application/pdf"
    assert download.headers["content-disposition"].startswith('attachment; filename="invoice.pdf"')
    assert download.content == pdf()
    assert error_code(files.content(Role.ADMIN, sent.json()["id"], preview=True)) == (
        404,
        "NOT_FOUND",
    )


# --- Who sees what ------------------------------------------------------------------------


def test_each_role_sees_only_its_files(
    files: Files, session_factory: Factory, org_b: World
) -> None:
    complaint_id = files.closing.at(C.IN_PROGRESS)
    mine = files.to_complaint(complaint_id, name="customer.jpg").json()["id"]
    job = files.to_job(complaint_id, name="technician.jpg").json()["id"]
    both = [("customer.jpg", "complaint"), ("technician.jpg", "job")]

    assert files.names(Role.ADMIN, complaint_id) == both
    assert files.names(Role.TECHNICIAN, complaint_id) == both
    # Never the technician's.
    assert files.names(Role.CUSTOMER, complaint_id) == [("customer.jpg", "complaint")]
    assert error_code(files.content(Role.CUSTOMER, job)) == (404, "NOT_FOUND")
    assert files.content(Role.TECHNICIAN, mine).status_code == 200

    other_customer, _ = _second_customer(session_factory, files.world)
    other_admin = org_b.clerk[Role.ADMIN]
    for stranger in (other_customer, other_admin):
        assert error_code(files.listed(stranger, complaint_id)) == (404, "NOT_FOUND")
        for file_id in (mine, job):
            assert error_code(files.content(stranger, file_id)) == (404, "NOT_FOUND")

    # A technician of another job of the same organization sees nothing of this one.
    second, _ = files.closing.second_technician()
    with pytest.raises(NotFoundError):
        ListComplaintFiles(files.uow).execute(second, complaint_id)


def test_a_released_technician_no_longer_sees_the_files(files: Files) -> None:
    complaint_id = files.closing.at(C.IN_PROGRESS)
    job = files.to_job(complaint_id).json()["id"]

    files.closing.release(complaint_id)

    assert error_code(files.listed(Role.TECHNICIAN, complaint_id)) == (404, "NOT_FOUND")
    assert error_code(files.content(Role.TECHNICIAN, job)) == (404, "NOT_FOUND")
    # The files of the job stay, for the admin and the next technician.
    assert files.content(Role.ADMIN, job).status_code == 200


# --- Drafts and the forms that use them ---------------------------------------------------


def test_a_draft_is_seen_by_nobody_until_a_note_uses_it(files: Files) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    draft = files.draft(complaint_id, name="detail.png", content=photo("PNG"))

    for who in (Role.CUSTOMER, Role.ADMIN):
        assert files.names(who, complaint_id) == []
    assert error_code(files.content(Role.CUSTOMER, str(draft))) == (404, "NOT_FOUND")

    note = call(
        files.app,
        files.world.clerk[Role.CUSTOMER],
        f"/api/v1/complaints/{complaint_id}/notes",
        method="POST",
        json={"body": "The photo shows it.", "evidence_ids": [str(draft)]},
        headers={"Idempotency-Key": key()},
    )

    assert note.status_code == 201, note.json()
    assert files.names(Role.ADMIN, complaint_id) == [("detail.png", "note")]
    assert str(files.row(draft).used_by_id) == note.json()["note_id"]
    with files.session_factory() as session:
        saved = session.get_one(ComplaintNote, UUID(note.json()["note_id"]))
    assert saved.evidence_item_ids == [str(draft)]

    # A file is used once.
    with pytest.raises(InvalidInputError, match="already sent"):
        files.closing.add_note(complaint_id, evidence_ids=[draft])


def test_a_form_takes_only_drafts_of_the_sender_from_their_side(
    files: Files, session_factory: Factory, org_b: World
) -> None:
    complaint_id = files.closing.at(C.IN_PROGRESS)
    other_complaint = files.closing.at(C.PENDING_ADMIN_REVIEW)
    technicians = files.draft(complaint_id, job=True)
    elsewhere = files.draft(other_complaint)
    used = UUID(files.to_complaint(complaint_id).json()["id"])
    org_b_closing = Closing(make_intake(session_factory, org_b))
    org_b_draft = Files(files.app, org_b_closing).draft(org_b_closing.at(C.PENDING_ADMIN_REVIEW))

    for wrong in (technicians, elsewhere, used, org_b_draft, uuid4()):
        with pytest.raises(InvalidInputError) as refused:
            files.closing.add_note(complaint_id, evidence_ids=[wrong])
        assert refused.value.details == {"field": "evidence_ids"}
    with pytest.raises(InvalidInputError, match="at most 20"):
        files.closing.add_note(complaint_id, evidence_ids=[uuid4() for _ in range(21)])

    # Another member of the same account cannot use it either: a draft is personal.
    mine = files.draft(complaint_id)
    other = files.world.person(Role.CUSTOMER, user_id=files.world.admin_id)
    with pytest.raises(InvalidInputError):
        files.closing.add_note(complaint_id, actor=other, evidence_ids=[mine])
    assert files.row(mine).used_for is None


def test_every_form_of_the_customer_takes_files(files: Files) -> None:
    closing = files.closing

    # The answer to a question of the admin.
    asked = closing.at(C.AWAITING_CUSTOMER_INFO)
    draft = files.draft(asked)
    answer = SubmitInformationResponse(files.uow).execute(
        closing.customer,
        closing.question(asked).id,
        {"details": "Room 204."},
        evidence_ids=[draft],
        idempotency_key=key(),
    )
    assert (files.row(draft).used_for, files.row(draft).used_by_id) == (
        FileUse.ANSWER,
        answer.response_id,
    )

    # "It is not fixed."
    not_fixed = closing.at(C.AWAITING_CUSTOMER_CONFIRMATION)
    draft = files.draft(not_fixed)
    ConfirmResolution(files.uow).execute(
        closing.customer,
        not_fixed,
        CompletionOutcome.NOT_FIXED,
        comment="Still wet.",
        evidence_ids=[draft],
        expected_version=closing.intake.row(not_fixed).version,
        idempotency_key=key(),
    )
    with files.session_factory() as session:
        response = session.get_one(InformationResponse, files.row(draft).used_by_id)
    assert files.row(draft).used_for is FileUse.NOT_FIXED
    assert response.evidence_item_ids == [str(draft)]

    # A reopening, after the end: only as a draft.
    completed = closing.at(C.COMPLETED)
    assert error_code(files.to_complaint(completed)) == (409, "COMPLAINT_STATE_CONFLICT")
    draft = files.draft(completed)
    with pytest.raises(StaleVersionError):
        ReopenComplaint(files.uow).execute(
            closing.customer,
            completed,
            reason="It leaks again.",
            evidence_ids=[draft],
            expected_version=closing.intake.row(completed).version - 1,
            idempotency_key=key(),
        )
    assert files.row(draft).used_for is None
    reopened = ReopenComplaint(files.uow).execute(
        closing.customer,
        completed,
        reason="It leaks again.",
        evidence_ids=[draft],
        expected_version=closing.intake.row(completed).version,
        idempotency_key=key(),
    )
    assert (files.row(draft).used_for, files.row(draft).used_by_id) == (
        FileUse.REOPEN,
        reopened.review_id,
    )
    with files.session_factory() as session:
        assert session.get_one(ApprovalRequest, reopened.review_id).complaint_id == completed


def test_the_report_and_the_answers_of_the_technician_take_files(files: Files) -> None:
    closing = files.closing
    complaint_id = closing.at(C.IN_PROGRESS)
    order = closing.order(complaint_id)
    customers = files.draft(complaint_id)
    with pytest.raises(InvalidInputError):
        SubmitCompletion(files.uow).execute(
            closing.technician,
            order.id,
            INCOMPLETE,
            evidence_ids=[customers],
            expected_version=order.version,
            idempotency_key=key(),
        )

    draft = files.draft(complaint_id, job=True, content=pdf(), name="readings.pdf")
    result = SubmitCompletion(files.uow).execute(
        closing.technician,
        order.id,
        INCOMPLETE,
        evidence_ids=[draft],
        expected_version=order.version,
        idempotency_key=key(),
    )
    with files.session_factory() as session:
        report = session.get_one(CompletionSubmission, result.submission_id)
    assert report.evidence_item_ids == [str(draft)]
    assert (files.row(draft).used_for, files.row(draft).used_by_id) == (
        FileUse.REPORT,
        result.submission_id,
    )

    closing.play()
    another = files.draft(complaint_id, job=True)
    answered = SubmitInformationResponse(files.uow).execute(
        closing.technician,
        closing.question(complaint_id).id,
        {"observations": "It drains.", "outcome": "fixed"},
        evidence_ids=[another],
        idempotency_key=key(),
    )
    assert answered.complaint_status is C.PENDING_REPORT_REVIEW
    assert files.row(another).used_for is FileUse.ANSWER
    assert files.names(Role.CUSTOMER, complaint_id) == []
    assert [name for name, _ in files.names(Role.ADMIN, complaint_id)] == [
        "readings.pdf",
        "pump.jpg",
    ]


# --- Who may upload, and when -------------------------------------------------------------


def test_only_the_right_person_uploads_at_the_right_time(
    files: Files, session_factory: Factory, org_b: World
) -> None:
    complaint_id = files.closing.at(C.ASSIGNED)
    order = files.closing.order(complaint_id).id
    to_complaint, to_job = f"/complaints/{complaint_id}/files", f"/work-orders/{order}/files"

    assert error_code(files.upload(Role.TECHNICIAN, to_complaint)) == (403, "PERMISSION_DENIED")
    assert error_code(files.upload(Role.ADMIN, to_complaint)) == (403, "PERMISSION_DENIED")
    assert error_code(files.upload(Role.CUSTOMER, to_job)) == (403, "PERMISSION_DENIED")
    assert error_code(files.upload(Role.ADMIN, to_job)) == (403, "PERMISSION_DENIED")
    # Before the start of the work.
    assert error_code(files.upload(Role.TECHNICIAN, to_job)) == (409, "WORK_ORDER_STATE_CONFLICT")

    other_customer, _ = _second_customer(session_factory, files.world)
    assert error_code(files.upload(other_customer, to_complaint)) == (404, "NOT_FOUND")
    assert error_code(files.upload(org_b.clerk[Role.CUSTOMER], to_complaint)) == (
        404,
        "NOT_FOUND",
    )
    cancelled = files.closing.at(C.CANCELLED)
    assert error_code(files.to_complaint(cancelled, draft=True)) == (
        409,
        "COMPLAINT_STATE_CONFLICT",
    )
    assert files.rows() == []


# --- Wrong files --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "name", "expected"),
    [
        (b"<html><script>alert(1)</script></html>", "pump.jpg", (415, "UNSUPPORTED_MEDIA_TYPE")),
        (photo("GIF", with_location=False), "pump.gif", (415, "UNSUPPORTED_MEDIA_TYPE")),
        (b"\x00\x00\x00\x18ftypmp42", "video.mp4", (415, "UNSUPPORTED_MEDIA_TYPE")),
        (photo()[:300], "pump.jpg", (422, "VALIDATION_FAILED")),
        (b"", "pump.jpg", (422, "VALIDATION_FAILED")),
        (pdf()[:30], "invoice.pdf", (422, "VALIDATION_FAILED")),
        (b"\xff\xd8\xff" + b"\x00" * MAX_FILE_BYTES, "pump.jpg", (413, "PAYLOAD_TOO_LARGE")),
    ],
)
def test_wrong_files_are_refused(
    files: Files, content: bytes, name: str, expected: tuple[int, str]
) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)

    assert error_code(files.to_complaint(complaint_id, content=content, name=name)) == expected
    assert files.rows() == []


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ("../../etc/passwd.jpg", "passwd.jpg"),
        ("C:\\Users\\me\\pump.jpg", "pump.jpg"),
        ("\u202egpj.exe", "gpj.exe"),
        ("...", "file"),
        ("x" * 400 + ".jpg", "x" * 200),
    ],
)
def test_odd_names_become_plain_names(files: Files, sent: str, shown: str) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)

    item = files.to_complaint(complaint_id, name=sent).json()

    assert item["file_name"] == shown
    assert "/" not in files.row(item["id"]).storage_key.rsplit("/", 1)[1]
    disposition = files.content(Role.ADMIN, item["id"]).headers["content-disposition"]
    assert disposition.startswith("attachment; filename=")
    assert disposition.endswith(".jpg")


def test_a_key_is_needed_and_means_one_upload(files: Files) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    same = key()

    missing = files.to_complaint(complaint_id, headers={})
    first = files.to_complaint(complaint_id, key=same)
    again = files.to_complaint(complaint_id, key=same)
    other_file = files.to_complaint(complaint_id, key=same, content=photo("PNG"))
    long_text = files.to_complaint(complaint_id, description="x" * 501)

    assert error_code(missing) == (422, "VALIDATION_FAILED")
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json()
    assert error_code(other_file) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert error_code(long_text) == (422, "VALIDATION_FAILED")
    assert len(files.rows()) == 1


# --- Limits -------------------------------------------------------------------------------


def test_a_complaint_has_at_most_twenty_files(files: Files) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    small = photo(size=(8, 8), with_location=False)
    for _ in range(FILES_PER_COMPLAINT - 1):
        assert files.to_complaint(complaint_id, content=small).status_code == 201
    # Drafts count too.
    files.draft(complaint_id, content=small)

    refused = files.to_complaint(complaint_id, content=small)

    assert error_code(refused) == (409, "FILE_LIMIT_REACHED")
    assert refused.json()["error"]["details"]["limit"] == FILES_PER_COMPLAINT


def test_a_person_uploads_at_most_so_many_files_an_hour(
    signed_in_app: FastAPI, files: Files
) -> None:
    signed_in_app.state.settings = signed_in_app.state.settings.model_copy(
        update={"files_per_hour": 2}
    )
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    other_complaint = files.closing.at(C.PENDING_ADMIN_REVIEW)

    assert files.to_complaint(complaint_id).status_code == 201
    assert files.to_complaint(other_complaint).status_code == 201
    refused = files.to_complaint(complaint_id)

    assert error_code(refused) == (429, "RATE_LIMITED")
    assert refused.json()["error"]["details"]["remaining"] == 0


# --- An upload that breaks off ------------------------------------------------------------


class _BreaksOnce(LocalFileStorage):
    """The folder is gone for a moment."""

    broken = True

    def save(self, key: str, content: bytes) -> None:
        if self.broken:
            self.broken = False
            raise ServiceUnavailableError()
        super().save(key, content)


def test_the_same_request_finishes_an_upload_that_broke_off(
    signed_in_app: FastAPI, files: Files, storage: LocalFileStorage
) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    signed_in_app.state.storage = _BreaksOnce(signed_in_app.state.settings.storage_folder)
    same = key()

    broken = files.to_complaint(complaint_id, key=same)

    assert error_code(broken) == (503, "SERVICE_UNAVAILABLE")
    (row,) = files.rows()
    assert row.status is EvidenceStatus.PENDING
    assert files.names(Role.CUSTOMER, complaint_id) == []

    again = files.to_complaint(complaint_id, key=same)

    assert again.status_code == 201
    assert again.json()["id"] == str(row.id)
    assert files.row(row.id).status is EvidenceStatus.AVAILABLE
    assert files.names(Role.CUSTOMER, complaint_id) == [("pump.jpg", "complaint")]


# --- The cleanup --------------------------------------------------------------------------


def test_unused_and_unfinished_files_are_deleted_and_nothing_else(
    files: Files, session_factory: Factory, storage: LocalFileStorage
) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    used = UUID(files.to_complaint(complaint_id).json()["id"])
    old_draft = files.draft(complaint_id)
    new_draft = files.draft(complaint_id)
    unfinished = files.draft(complaint_id)
    with session_factory.begin() as session:
        for file_id, age, status in (
            (used, timedelta(days=3), EvidenceStatus.AVAILABLE),
            (old_draft, timedelta(hours=25), EvidenceStatus.AVAILABLE),
            (unfinished, timedelta(hours=2), EvidenceStatus.PENDING),
        ):
            row = session.get_one(EvidenceItem, file_id)
            row.created_at, row.status = datetime.now(UTC) - age, status
    keys = {file_id: files.row(file_id).storage_key for file_id in (old_draft, unfinished)}

    def clean() -> int:
        return DiscardUnusedFiles(
            SqlEvidenceDirectory(session_factory), files.uow, storage
        ).execute()

    assert clean() == 2
    assert clean() == 0

    assert {row.id for row in files.rows()} == {used, new_draft}
    for storage_key in keys.values():
        for gone in (storage_key, preview_key(storage_key)):
            with pytest.raises(FileMissingError):
                storage.read(gone)
    assert storage.read(files.row(used).storage_key)
    # A form that comes too late finds nothing.
    with pytest.raises(InvalidInputError):
        files.closing.add_note(complaint_id, evidence_ids=[old_draft])


def test_the_cleanup_finishes_what_it_started(
    files: Files, session_factory: Factory, storage: LocalFileStorage
) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    started = files.draft(complaint_id)
    with session_factory.begin() as session:
        session.get_one(EvidenceItem, started).status = EvidenceStatus.REJECTED

    deleted = DiscardUnusedFiles(
        SqlEvidenceDirectory(session_factory), files.uow, storage
    ).execute()

    assert deleted == 1
    assert files.rows() == []


def test_a_draft_used_while_the_cleanup_looks_stays(
    files: Files, session_factory: Factory, storage: LocalFileStorage
) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    draft = files.draft(complaint_id)
    with session_factory.begin() as session:
        session.get_one(EvidenceItem, draft).created_at = datetime.now(UTC) - timedelta(days=2)

    class UsedMeanwhile(SqlEvidenceDirectory):
        def unused(self, **limits: Any) -> Any:
            found = super().unused(**limits)
            if files.row(draft).used_for is None:
                files.closing.add_note(complaint_id, evidence_ids=[draft])
            return found

    deleted = DiscardUnusedFiles(UsedMeanwhile(session_factory), files.uow, storage).execute()

    assert deleted == 0
    assert files.row(draft).used_for is FileUse.NOTE


# --- Without HTTP -------------------------------------------------------------------------


def test_the_use_case_checks_the_permission_and_the_account(files: Files) -> None:
    complaint_id = files.closing.at(C.PENDING_ADMIN_REVIEW)
    upload = UploadComplaintFile(files.uow, files.app.state.storage)
    stranger = files.world.person(Role.CUSTOMER, accounts=set())

    with pytest.raises(NotFoundError):
        upload.execute(
            stranger, complaint_id, FileUpload(name="a.jpg", content=photo()), idempotency_key=key()
        )
    assert files.rows() == []
