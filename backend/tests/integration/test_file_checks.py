"""The virus scan of files of complaints and jobs (ADR 0015): what people see before and after
it, and what happens when the scanner or a worker fails. Every file here is made by the test."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.evidence.checking import (
    CHECK_FILE_EVENT,
    FIRST_WAIT,
    LONGEST_WAIT,
    ResumeFileChecks,
)
from app.application.evidence.cleanup import DiscardUnusedFiles
from app.application.files import FileMissingError
from app.application.scanning import FileLockedError, VirusScanner
from app.common.exceptions import InvalidInputError, ServiceUnavailableError
from app.config import Settings
from app.domain.complaints.enums import ComplaintStatus
from app.domain.evidence.enums import EvidenceStatus, FileRefusal, FileUse
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import (
    AuditEvent,
    ComplaintNote,
    EvidenceItem,
    OutboxEvent,
)
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.infrastructure.repositories.evidence import SqlEvidenceDirectory
from app.infrastructure.scanners import FAKE_VIRUS, FakeScanner, NoScanner
from app.infrastructure.storage.local import LocalFileStorage
from app.workers.jobs import Envelope, Services, check_file, direct_handlers
from tests.clamav import BAD_ANSWERS, fake_clamav
from tests.images import pdf
from tests.integration.signin import FakeClerk, error_code
from tests.integration.test_closing import Closing
from tests.integration.test_endpoints import _second_customer
from tests.integration.test_files import Files
from tests.integration.test_intake import make_intake
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
S = EvidenceStatus
VIRUS = pdf().replace(b"%%EOF", FAKE_VIRUS + b"\n%%EOF")


class Scanner:
    """Counts, and does what a test says in the middle of a scan."""

    def __init__(self) -> None:
        self.calls = 0
        self.during: Any = lambda path: None

    def scan(self, path: Path) -> None:
        self.calls += 1
        self.during(path)
        FakeScanner().scan(path)


class Checks:
    def __init__(self, files: Files, services: Services, scanner: Scanner) -> None:
        self.files = files
        self.services = services
        self.scanner = scanner
        self.factory = files.session_factory

    def work(self, scanner: VirusScanner | None = None) -> None:
        """Every check that is due now, as the dispatcher and a worker do it."""
        services = replace(self.services, scanner=scanner or self.scanner)
        OutboxDispatcher(
            self.factory,
            {CHECK_FILE_EVENT: direct_handlers(services)[CHECK_FILE_EVENT]},
            self.files.world.organization_id,
        ).run_once()

    def resume(self, after: timedelta) -> int:
        """Of this organization only: the other tests share the database."""
        before = self.events()
        ResumeFileChecks(SqlEvidenceDirectory(self.factory), self.files.uow).execute(
            now=datetime.now(UTC) + after
        )
        return self.events() - before

    def events(self) -> int:
        with self.factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(OutboxEvent)
                    .where(
                        OutboxEvent.organization_id == self.files.world.organization_id,
                        OutboxEvent.event_type == CHECK_FILE_EVENT,
                    )
                )
                or 0
            )

    def envelope(self, file_id: UUID) -> Envelope:
        with self.factory() as session:
            event = session.scalars(
                select(OutboxEvent).where(OutboxEvent.aggregate_id == file_id)
            ).one()
        return Envelope(
            event_id=event.id,
            organization_id=event.organization_id,
            record_id=file_id,
            attempt=1,
        )

    def audit(self, file_id: UUID) -> list[tuple[str, str | None]]:
        with self.factory() as session:
            rows = session.scalars(
                select(AuditEvent)
                .where(AuditEvent.resource_id == file_id)
                .where(AuditEvent.action != "evidence.uploaded")
            )
            return [(row.action, row.reason) for row in rows]

    def state(self, who: Role | str, complaint_id: UUID) -> list[tuple[str, str | None]]:
        items = self.files.listed(who, complaint_id).json()["items"]
        return [(item["state"], item["refusal"]) for item in items]

    def upload(self, complaint_id: UUID, content: bytes | None = None, **options: Any) -> UUID:
        sent = self.files.to_complaint(
            complaint_id, content=content or pdf(), name="invoice.pdf", **options
        )
        assert sent.status_code == 201, sent.json()
        assert sent.json()["state"] == "checking"
        return UUID(sent.json()["id"])


@pytest.fixture
def checks(
    signed_in_app: FastAPI, session_factory: Factory, org_a: World, db_settings: Settings
) -> Checks:
    files = Files(signed_in_app, Closing(make_intake(session_factory, org_a)))
    services = Services.build(db_settings, session_factory=session_factory, provider=FakeClerk())
    return Checks(files, services, Scanner())


@pytest.fixture
def complaint_id(checks: Checks) -> UUID:
    return checks.files.closing.at(C.PENDING_ADMIN_REVIEW)


@pytest.fixture
def storage(db_settings: Settings) -> LocalFileStorage:
    return LocalFileStorage(db_settings.storage_folder)


# --- What people see ----------------------------------------------------------------------


def test_nobody_opens_a_pdf_before_its_scan(checks: Checks, complaint_id: UUID) -> None:
    file_id = checks.upload(complaint_id)

    for who in (Role.CUSTOMER, Role.ADMIN):
        assert checks.state(who, complaint_id) == [("checking", None)]
        assert error_code(checks.files.content(who, str(file_id))) == (409, "FILE_NOT_READY")

    checks.work()

    for who in (Role.CUSTOMER, Role.ADMIN):
        assert checks.state(who, complaint_id) == [("available", None)]
        assert checks.files.content(who, str(file_id)).content == pdf()
    assert checks.audit(file_id) == [("evidence.checked", None)]


def test_a_photo_needs_no_scan(checks: Checks, complaint_id: UUID) -> None:
    """The server has written it anew."""
    sent = checks.files.to_complaint(complaint_id).json()

    assert sent["state"] == "available"
    assert checks.events() == 0
    assert checks.files.content(Role.ADMIN, sent["id"]).status_code == 200


def test_a_virus_is_deleted_and_everybody_sees_why(
    checks: Checks, complaint_id: UUID, storage: LocalFileStorage
) -> None:
    file_id = checks.upload(complaint_id, VIRUS)
    checks.work()

    for who in (Role.CUSTOMER, Role.ADMIN):
        assert checks.state(who, complaint_id) == [("refused", "virus")]
        refused = checks.files.content(who, str(file_id))
        assert error_code(refused) == (409, "FILE_NOT_READY")
        assert "did not pass" in refused.json()["error"]["message"]
    with pytest.raises(FileMissingError):
        storage.read(checks.files.row(file_id).storage_key)
    assert checks.audit(file_id) == [("evidence.refused", "virus")]


def test_the_state_tells_nobody_else_about_a_file(
    checks: Checks, session_factory: Factory, org_b: World
) -> None:
    complaint_id = checks.files.closing.at(C.IN_PROGRESS)
    customers = checks.upload(complaint_id)
    job = checks.files.to_job(complaint_id, content=pdf(), name="readings.pdf").json()["id"]
    second, _ = _second_customer(session_factory, checks.files.world)

    # The customer never sees the technician's, in no state.
    assert checks.state(Role.CUSTOMER, complaint_id) == [("checking", None)]
    assert len(checks.state(Role.TECHNICIAN, complaint_id)) == 2
    assert error_code(checks.files.content(Role.CUSTOMER, job)) == (404, "NOT_FOUND")
    for stranger in (second, org_b.clerk[Role.ADMIN]):
        for file_id in (str(customers), job):
            assert error_code(checks.files.content(stranger, file_id)) == (404, "NOT_FOUND")


# --- Forms --------------------------------------------------------------------------------


def test_a_form_does_not_wait_for_the_scan(checks: Checks, complaint_id: UUID) -> None:
    good, bad = (checks.upload(complaint_id, one, draft=True) for one in (pdf(), VIRUS))

    note = checks.files.closing.add_note(complaint_id, evidence_ids=[good, bad])
    checks.work()

    rows = {one: checks.files.row(one) for one in (good, bad)}
    assert (rows[good].status, rows[bad].status) == (S.AVAILABLE, S.REFUSED)
    assert {row.used_for for row in rows.values()} == {FileUse.NOTE}
    # The words of the customer stay, whatever the scanner says.
    with checks.factory() as session:
        saved = session.get_one(ComplaintNote, note.id)
    assert saved.evidence_item_ids == [str(good), str(bad)]


def test_a_form_refuses_a_draft_that_did_not_pass(checks: Checks, complaint_id: UUID) -> None:
    draft = checks.upload(complaint_id, VIRUS, draft=True)
    checks.work()

    with pytest.raises(InvalidInputError, match="virus check"):
        checks.files.closing.add_note(complaint_id, evidence_ids=[draft])


# --- Failures -----------------------------------------------------------------------------


def test_without_a_scanner_the_file_waits_and_is_checked_later(
    checks: Checks, complaint_id: UUID, storage: LocalFileStorage
) -> None:
    file_id = checks.upload(complaint_id)
    checks.work(NoScanner())

    assert checks.state(Role.CUSTOMER, complaint_id) == [("checking", None)]
    assert storage.read(checks.files.row(file_id).storage_key) == pdf()
    # The rest of the complaint goes on.
    assert checks.files.closing.intake.row(complaint_id).status is C.PENDING_ADMIN_REVIEW

    assert checks.resume(FIRST_WAIT) == 0
    assert checks.resume(3 * FIRST_WAIT) == 1
    # There is an event now, so nobody asks a second time.
    assert checks.resume(3 * FIRST_WAIT) == 0
    checks.work()
    assert checks.state(Role.CUSTOMER, complaint_id) == [("available", None)]
    assert checks.resume(LONGEST_WAIT * 2) == 0


# An encrypted file does not wait: it is refused, see below.
@pytest.mark.parametrize("answer", sorted(set(BAD_ANSWERS) - {"encrypted"}))
def test_without_a_clear_answer_of_clamav_the_file_waits(
    checks: Checks, complaint_id: UUID, answer: str
) -> None:
    file_id = checks.upload(complaint_id)
    with fake_clamav(BAD_ANSWERS[answer]) as scanner:
        checks.work(scanner)

    assert checks.state(Role.CUSTOMER, complaint_id) == [("checking", None)]
    for who in (Role.CUSTOMER, Role.ADMIN):
        assert error_code(checks.files.content(who, str(file_id))) == (409, "FILE_NOT_READY")

    assert checks.resume(3 * FIRST_WAIT) == 1
    with fake_clamav() as scanner:
        checks.work(scanner)
    assert checks.files.content(Role.ADMIN, str(file_id)).content == pdf()


def test_a_file_that_always_fails_is_tried_less_and_less(
    checks: Checks, complaint_id: UUID
) -> None:
    file_id = checks.upload(complaint_id)
    checks.work(NoScanner())
    with checks.factory.begin() as session:
        session.get_one(EvidenceItem, file_id).check_attempts = 2000

    assert checks.resume(LONGEST_WAIT - timedelta(minutes=5)) == 0
    assert checks.resume(LONGEST_WAIT + timedelta(minutes=5)) == 1


def test_a_worker_that_dies_is_followed_by_another(checks: Checks, complaint_id: UUID) -> None:
    file_id = checks.upload(complaint_id)
    envelope = checks.envelope(file_id)
    services = replace(checks.services, scanner=checks.scanner)

    def die(path: Path) -> None:
        # As if the process had ended: nothing is saved after this.
        raise SystemExit

    checks.scanner.during = die
    with pytest.raises(SystemExit):
        check_file(services, envelope)
    row = checks.files.row(file_id)
    assert (row.status, row.check_attempts) == (S.CHECKING, 1)

    # The queue gives the same message to another worker, and later once more by mistake.
    checks.scanner.during = lambda path: None
    for _ in range(2):
        check_file(services, envelope)
    assert checks.files.row(file_id).status is S.AVAILABLE
    assert checks.scanner.calls == 2
    assert checks.audit(file_id) == [("evidence.checked", None)]


def test_two_workers_at_once_save_one_result(checks: Checks, complaint_id: UUID) -> None:
    file_id = checks.upload(complaint_id, VIRUS)
    services = replace(checks.services, scanner=checks.scanner)
    envelope = checks.envelope(file_id)

    def faster(path: Path) -> None:
        checks.scanner.during = lambda path: None
        check_file(services, replace(envelope, event_id=uuid4()))

    checks.scanner.during = faster
    check_file(services, envelope)

    assert checks.scanner.calls == 2
    assert checks.audit(file_id) == [("evidence.refused", "virus")]


def test_a_file_that_was_taken_away_is_refused(
    checks: Checks, complaint_id: UUID, storage: LocalFileStorage
) -> None:
    before = checks.upload(complaint_id)
    storage.delete(checks.files.row(before).storage_key)
    during = checks.upload(complaint_id)

    def take_away(path: Path) -> None:
        path.unlink()

    class Protection(Scanner):
        def scan(self, path: Path) -> None:
            take_away(path)

    checks.work(Protection())

    for file_id in (before, during):
        row = checks.files.row(file_id)
        assert (row.status, row.refusal) == (S.REFUSED, FileRefusal.FILE_MISSING)


def test_a_protected_pdf_is_refused_and_says_why(
    checks: Checks, storage: LocalFileStorage, complaint_id: UUID
) -> None:
    """No later scan can look into it, so it would wait for ever and nobody would know why."""
    file_id = checks.upload(complaint_id)

    class Locked:
        def scan(self, _: Path) -> None:
            raise FileLockedError()

    # It was waiting already, as the files from before this reason existed.
    checks.work(NoScanner())
    assert checks.state(Role.CUSTOMER, complaint_id) == [("checking", None)]
    checks.resume(LONGEST_WAIT)
    checks.work(Locked())

    for who in (Role.CUSTOMER, Role.ADMIN):
        assert checks.state(who, complaint_id) == [("refused", "encrypted")]
    assert checks.audit(file_id) == [("evidence.refused", "encrypted")]
    with pytest.raises(FileMissingError):
        storage.read(checks.files.row(file_id).storage_key)
    assert checks.resume(LONGEST_WAIT) == 0


def test_a_virus_that_cannot_be_deleted_yet_is_never_shown(
    checks: Checks, complaint_id: UUID, db_settings: Settings
) -> None:
    file_id = checks.upload(complaint_id, VIRUS)

    class Stuck(LocalFileStorage):
        def delete(self, key: str) -> None:
            raise ServiceUnavailableError()

    stuck = replace(
        checks.services, scanner=checks.scanner, storage=Stuck(db_settings.storage_folder)
    )
    envelope = checks.envelope(file_id)
    with pytest.raises(ServiceUnavailableError):
        check_file(stuck, envelope)
    assert checks.files.row(file_id).status is S.CHECKING
    assert error_code(checks.files.content(Role.ADMIN, str(file_id))) == (409, "FILE_NOT_READY")

    check_file(replace(checks.services, scanner=checks.scanner), envelope)
    assert checks.files.row(file_id).refusal is FileRefusal.VIRUS


def test_the_cleanup_and_a_scan_do_not_disturb_each_other(
    checks: Checks, complaint_id: UUID, storage: LocalFileStorage
) -> None:
    unused = checks.upload(complaint_id, draft=True)
    refused_draft = checks.upload(complaint_id, VIRUS, draft=True)
    refused = checks.upload(complaint_id, VIRUS)

    def clean() -> None:
        with checks.factory.begin() as session:
            for file_id in (unused, refused_draft, refused):
                row = session.get(EvidenceItem, file_id)
                if row is not None:
                    row.created_at = datetime.now(UTC) - timedelta(days=2)
        DiscardUnusedFiles(
            SqlEvidenceDirectory(checks.factory), checks.files.uow, storage
        ).execute()

    services = replace(checks.services, scanner=checks.scanner)
    check_file(services, checks.envelope(refused_draft))
    check_file(services, checks.envelope(refused))
    checks.scanner.during = lambda path: clean()
    check_file(services, checks.envelope(unused))

    # A refused file that belongs to something stays, so that people see what happened.
    assert [row.id for row in checks.files.rows()] == [refused]
