"""The exit criterion of Phase 11, the whole way over HTTP (Doc 12 Phase 11, ADR 0015, Part E).

A customer reports a problem with a photo and a PDF, a technician does the work, an admin decides
what the customer may read, and the customer reads it and says that it is fixed. The workers run
their real jobs. Only the virus scanner and the provider of the emails are stand-ins.
"""

from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from app.application.evidence.checking import CHECK_FILE_EVENT
from app.config import Settings
from app.domain.complaints.enums import ComplaintStatus
from app.domain.notifications.enums import EmailStatus, NotificationType
from app.domain.organizations.enums import Role
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.infrastructure.scanners import FakeScanner
from app.workers.jobs import Services, direct_handlers
from tests.images import pdf
from tests.integration.signin import error_code
from tests.integration.test_emails import FakePost, Mail
from tests.integration.test_files import Files
from tests.integration.test_intake import Http, make_intake
from tests.integration.world import World

pytestmark = pytest.mark.integration
C = ComplaintStatus
N = NotificationType
PROBLEM = "Water drips on the bed."


def _version(http: Http, role: Role, path: str) -> int:
    return int(http(role, path).json()["version"])


def _ok(response: Any) -> Any:
    assert response.status_code in (200, 201), response.text
    return response.json()


def _heard(http: Http, role: Role) -> list[tuple[str, str | None]]:
    """What the person was told, oldest first, and the complaint that a click opens."""
    items = _ok(http(role, "/notifications"))["items"]
    return [(one["type"], one["complaint_id"]) for one in reversed(items)]


def test_from_the_report_of_a_problem_to_the_report_for_the_customer(
    signed_in_app: FastAPI,
    session_factory: sessionmaker[Session],
    org_a: World,
    db_settings: Settings,
) -> None:
    post = FakePost()
    services = replace(
        Services.build(db_settings, session_factory=session_factory, email_sender=post),
        scanner=FakeScanner(),
    )
    mail = Mail(make_intake(session_factory, org_a), services, post)
    mail.allow(everybody=True)
    files = Files(signed_in_app, mail)
    http = Http(signed_in_app, org_a)
    # The world has notifications of its own.
    before = {role: _heard(http, role) for role in Role}

    def work() -> None:
        """Everything that waits for a worker: the workflow, the scans, and the emails."""
        mail.play()
        scan = {CHECK_FILE_EVENT: direct_handlers(services)[CHECK_FILE_EVENT]}
        OutboxDispatcher(session_factory, scan, org_a.organization_id).run_once()
        mail.work()

    # The customer reports it, with a photo and a PDF.
    asset = str(mail.intake.asset_id)
    created = _ok(http(Role.CUSTOMER, "/complaints", {"asset_id": asset, "description": PROBLEM}))
    complaint_id = UUID(created["complaint_id"])
    reference = created["display_reference"]
    complaint = f"/complaints/{complaint_id}"
    photo = _ok(files.to_complaint(complaint_id))["id"]
    invoice = _ok(files.to_complaint(complaint_id, content=pdf(), name="invoice.pdf"))["id"]
    # Nobody opens the PDF before its scan, and the complaint does not wait for it.
    assert error_code(files.content(Role.ADMIN, invoice)) == (409, "FILE_NOT_READY")
    work()
    for file_id in (photo, invoice):
        assert files.content(Role.ADMIN, file_id).status_code == 200

    # An admin accepts it and chooses the technician.
    def decide(address: str = "decision", **body: Any) -> None:
        (waiting,) = _ok(http(Role.ADMIN, complaint))["pending_reviews"]
        review = f"/reviews/{waiting['review_id']}"
        body["expected_version"] = _version(http, Role.ADMIN, review)
        _ok(http(Role.ADMIN, f"{review}/{address}", body))
        work()

    decide(decision="approve")
    decide("assignment-decision", decision="approve", technician_id=str(mail.technician_id))

    # The technician does the work, and reports it with a photo that shows the result.
    job = f"/work-orders/{mail.order(complaint_id).id}"
    _ok(
        http(
            Role.TECHNICIAN,
            f"{job}/start",
            {"expected_version": _version(http, Role.TECHNICIAN, job)},
        )
    )
    result = _ok(files.to_job(complaint_id, name="after.jpg"))["id"]
    private = _ok(files.to_job(complaint_id, name="private.jpg"))["id"]
    report = {
        "work_performed": ["Cleaned the line."],
        "observations": ["It drains.", "INTERNAL: an old unit."],
        "parts_used": ["Seal 12 mm"],
        "outcome": "fixed",
        "technician_notes": "INTERNAL: nobody was at home.",
        "expected_version": _version(http, Role.TECHNICIAN, job),
    }
    _ok(http(Role.TECHNICIAN, f"{job}/completion", report))
    work()
    assert _ok(http(Role.CUSTOMER, f"{complaint}/reports"))["items"] == []

    # The admin decides what the customer may read.
    decide(
        decision="approve",
        comment="INTERNAL: well done.",
        customer_report={"shown_observations": [0], "file_ids": [result]},
    )

    # The customer reads what was done, and opens the photo.
    answer = http(Role.CUSTOMER, f"{complaint}/reports")
    (shown,) = _ok(answer)["items"]
    assert shown["complaint_reference"] == reference
    assert (shown["work_performed"], shown["observations"], shown["parts_used"]) == (
        ["Cleaned the line."],
        ["It drains."],
        ["Seal 12 mm"],
    )
    assert [one["id"] for one in shown["files"]] == [result]
    assert "INTERNAL" not in answer.text
    assert files.content(Role.CUSTOMER, result).status_code == 200
    assert error_code(files.content(Role.CUSTOMER, private)) == (404, "NOT_FOUND")

    # The customer says that it is fixed, and the complaint ends.
    version = _version(http, Role.CUSTOMER, complaint)
    _ok(
        http(
            Role.CUSTOMER,
            f"{complaint}/resolution",
            {"outcome": "fixed", "expected_version": version},
        )
    )
    work()
    assert mail.intake.row(complaint_id).status is C.COMPLETED

    # Everybody was told in the app, and nobody twice.
    def told(role: Role) -> list[tuple[str, str | None]]:
        return _heard(http, role)[len(before[role]) :]

    here = str(complaint_id)
    assert sorted(told(Role.CUSTOMER)) == sorted(
        (type_.value, here)
        for type_ in (
            N.COMPLAINT_ACCEPTED,
            N.TECHNICIAN_ASSIGNED,
            N.WORK_STARTED,
            N.WORK_FINISHED,
        )
    )
    assert told(Role.TECHNICIAN) == [(N.JOB_ASSIGNED.value, None)]
    assert sorted(told(Role.ADMIN)) == sorted(
        (type_.value, here)
        for type_ in (
            N.COMPLAINT_REPORTED,
            N.TECHNICIAN_NEEDED,
            N.REPORT_SUBMITTED,
            N.COMPLAINT_COMPLETED,
        )
    )
    # By email only what matters: one to the technician, and one to the customer.
    assert {one.status for one in mail.emails()} == {EmailStatus.SENT}
    order = mail.order(complaint_id)
    assert [(one.to, one.subject) for one in post.delivered.values()] == [
        (mail.address(mail.technician.user_id), f"{order.reference}: You have a new job"),
        (mail.address(mail.customer.user_id), f"{reference}: Is it fixed?"),
    ]
    assert len(post.asked) == 2
    for sent in post.delivered.values():
        assert PROBLEM not in sent.text + sent.html
