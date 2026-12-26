"""The report for the customer: what is in it, what never is, and who may read it (ADR 0015)."""

import json
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.completion_reports.read import ListCompletionReports
from app.application.reviews.report_decisions import AcceptReport, RequestReportChanges
from app.application.work_orders.ports import NewWorkUpdate
from app.application.work_orders.technician import AddWorkUpdate
from app.common.exceptions import InvalidInputError, NotFoundError
from app.domain.complaints.enums import ComplaintStatus
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import CompletionContent
from app.domain.work_orders.customer_report import ReportChoices
from app.domain.work_orders.enums import CompletionOutcome, WorkUpdateType
from app.infrastructure.database.models import Asset, CompletionReport, EvidenceItem
from tests.images import pdf
from tests.integration.signin import call, error_code
from tests.integration.test_closing import Closing
from tests.integration.test_endpoints import _second_customer
from tests.integration.test_files import Files
from tests.integration.test_intake import Http, key, make_intake
from tests.integration.test_work import INCOMPLETE, NOT_FIXED
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus

NOTES = "INTERNAL: the customer was rude."
UPDATE = "INTERNAL: the pressure was measured."
COMMENT = "INTERNAL: well done."
SEEN = "The room is dirty."
CONTENT = CompletionContent(
    work_performed=("Cleaned the line.", "Moved the boxes."),
    observations=("It drains.", SEEN),
    parts_used=("Seal 12 mm", "Tape"),
    outcome=CompletionOutcome.FIXED,
    technician_notes=NOTES,
)
CHOICES = ReportChoices(
    hidden_work=frozenset({1}), hidden_parts=frozenset({1}), shown_observations=frozenset({0})
)


@pytest.fixture
def closing(session_factory: Factory, org_a: World) -> Closing:
    return Closing(make_intake(session_factory, org_a))


@pytest.fixture
def files(signed_in_app: FastAPI, closing: Closing) -> Files:
    return Files(signed_in_app, closing)


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def _rows(closing: Closing, complaint_id: UUID) -> list[CompletionReport]:
    with closing.session_factory() as session:
        return list(
            session.scalars(
                select(CompletionReport).where(CompletionReport.complaint_id == complaint_id)
            )
        )


def _reports(files: Files, who: Role | str, complaint_id: UUID) -> list[dict[str, Any]]:
    response = call(files.app, files.clerk(who), f"/api/v1/complaints/{complaint_id}/reports")
    assert response.status_code == 200, response.json()
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def _write_down(closing: Closing, complaint_id: UUID) -> None:
    AddWorkUpdate(closing.uow).execute(
        closing.intake.technician,
        closing.order(complaint_id).id,
        NewWorkUpdate(update_type=WorkUpdateType.OBSERVATION, description=UPDATE),
        idempotency_key=key(),
    )


# --- What is in it ------------------------------------------------------------------------


def test_the_customer_reads_what_was_done_and_nothing_internal(
    files: Files, closing: Closing
) -> None:
    complaint_id = closing.at(C.IN_PROGRESS)
    _write_down(closing, complaint_id)
    hidden = files.to_job(complaint_id, name="hidden.jpg").json()["id"]
    closing.submit(complaint_id, CONTENT)
    closing.play()
    closing.decide(AcceptReport, complaint_id, COMMENT, customer_report=CHOICES)

    # Accepted, and the job is not finished yet: only the admin sees it.
    assert _reports(files, Role.CUSTOMER, complaint_id) == []
    (early,) = _reports(files, Role.ADMIN, complaint_id)
    assert early["finished_at"] is None
    closing.play()

    (report,) = _reports(files, Role.CUSTOMER, complaint_id)
    assert report["work_performed"] == ["Cleaned the line."]
    assert report["parts_used"] == ["Seal 12 mm"]
    assert report["observations"] == ["It drains."]
    assert (report["outcome"], report["files"]) == ("fixed", [])
    assert report["complaint_reference"] == closing.intake.row(complaint_id).reference
    assert report["finished_at"] is not None
    assert report["equipment"]["id"] == str(closing.intake.asset_id)
    assert _reports(files, Role.ADMIN, complaint_id) == [report]

    said = json.dumps(report)
    technician = closing.order(complaint_id)
    for internal in ("INTERNAL", SEEN, "Moved the boxes.", "Tape", hidden, "Technician"):
        assert internal not in said, internal
    assert str(technician.id) not in said
    assert error_code(files.content(Role.CUSTOMER, hidden)) == (404, "NOT_FOUND")


def test_without_choices_only_the_work_and_the_parts(files: Files, closing: Closing) -> None:
    """As a decision in the chat is, which has no choices."""
    complaint_id = closing.reported(CONTENT)
    closing.decide(AcceptReport, complaint_id)
    closing.play()

    (report,) = _reports(files, Role.CUSTOMER, complaint_id)

    assert report["work_performed"] == list(CONTENT.work_performed)
    assert report["parts_used"] == list(CONTENT.parts_used)
    assert (report["observations"], report["files"]) == ([], [])


def test_it_keeps_its_sources_and_the_equipment_of_that_day(files: Files, closing: Closing) -> None:
    complaint_id = closing.at(C.IN_PROGRESS)
    shown = files.to_job(complaint_id, name="after.jpg").json()["id"]
    closing.submit(complaint_id, CONTENT)
    closing.play()
    submission = closing.latest_submission(complaint_id)
    closing.decide(
        AcceptReport,
        complaint_id,
        customer_report=replace(CHOICES, file_ids=frozenset({UUID(shown)})),
    )
    closing.play()
    before = _reports(files, Role.CUSTOMER, complaint_id)

    (row,) = _rows(closing, complaint_id)
    assert row.completion_submission_id == submission
    assert row.work_order_id == closing.order(complaint_id).id
    assert row.evidence_item_ids == [shown]
    assert row.choices == {"hidden_work": [1], "hidden_parts": [1], "shown_observations": [0]}
    assert row.generator == "rules-1"
    (audit,) = [
        one for one in closing.intake.audit(complaint_id) if one.action == "report.accepted"
    ]
    assert audit.changes is not None
    assert audit.changes["completion_report"] == str(row.id)
    assert audit.changes["customer_report"]["file_ids"] == [shown]

    with closing.session_factory.begin() as session:
        session.get_one(Asset, closing.intake.asset_id).model = "Another one"
    assert _reports(files, Role.CUSTOMER, complaint_id) == before


def test_each_finished_job_has_its_own_report(files: Files, closing: Closing) -> None:
    complaint_id = closing.reported(CONTENT)
    closing.decide(AcceptReport, complaint_id)
    closing.play()
    closing.confirm(complaint_id, CompletionOutcome.NOT_FIXED, comment="It leaks again.")
    closing.play()
    # The first job was finished, so its report stays.
    (first,) = _reports(files, Role.CUSTOMER, complaint_id)
    closing.second_pass(complaint_id)

    newest, oldest = _reports(files, Role.CUSTOMER, complaint_id)

    assert oldest == first
    assert newest["report_id"] != first["report_id"]


# --- When there is one --------------------------------------------------------------------


def test_only_an_accepted_report_makes_one(files: Files, closing: Closing) -> None:
    incomplete = closing.reported(INCOMPLETE)
    not_fixed = closing.reported(NOT_FIXED)
    sent_back = closing.reported()
    closing.decide(RequestReportChanges, sent_back, "Which parts?")
    closing.play()

    for complaint_id in (incomplete, not_fixed, sent_back):
        assert _rows(closing, complaint_id) == []
        assert _reports(files, Role.CUSTOMER, complaint_id) == []


def test_impossible_choices_change_nothing(files: Files, closing: Closing) -> None:
    complaint_id = closing.at(C.IN_PROGRESS)
    mine = files.to_complaint(complaint_id).json()["id"]
    waiting = files.to_job(complaint_id, content=pdf(), name="manual.pdf").json()
    assert waiting["state"] == "checking"
    other = closing.world.ids[EvidenceItem]  # Of another complaint.
    closing.submit(complaint_id, CONTENT)
    closing.play()

    impossible = [
        ReportChoices(hidden_work=frozenset({0, 1})),
        ReportChoices(hidden_parts=frozenset({2})),
        *(
            ReportChoices(file_ids=frozenset({UUID(str(one))}))
            for one in (mine, waiting["id"], other, uuid4())
        ),
    ]
    for choices in impossible:
        with pytest.raises(InvalidInputError):
            closing.decide(AcceptReport, complaint_id, customer_report=choices)
    with pytest.raises(InvalidInputError):
        closing.decide(RequestReportChanges, complaint_id, "Why?", customer_report=ReportChoices())

    assert _rows(closing, complaint_id) == []
    assert closing.complaint_status(complaint_id) is C.PENDING_REPORT_REVIEW


def test_accepting_twice_over_http_makes_one_report(
    http: Http, files: Files, closing: Closing
) -> None:
    complaint_id = closing.at(C.IN_PROGRESS)
    shared = files.to_job(complaint_id, name="after.jpg").json()["id"]
    files.to_job(complaint_id, content=pdf(), name="waits.pdf")
    files.to_complaint(complaint_id)
    closing.submit(complaint_id, CONTENT)
    closing.play()
    (waiting,) = http(Role.ADMIN, f"/complaints/{complaint_id}").json()["pending_reviews"]
    path = f"/reviews/{waiting['review_id']}"
    review = http(Role.ADMIN, path).json()
    # Only what can be shared is offered.
    assert [file["id"] for file in review["shareable_files"]] == [shared]
    body = {
        "decision": "approve",
        "expected_version": review["version"],
        "customer_report": {"hidden_work": [1], "file_ids": [shared]},
    }
    same = key()

    for wrong in ({"hidden_work": [-1]}, {"title": "Other"}):
        refused = http(Role.ADMIN, f"{path}/decision", body | {"customer_report": wrong})
        assert refused.status_code in (400, 422)
    refused = http(Role.ADMIN, f"{path}/decision", body | {"decision": "request_changes"})
    assert refused.status_code == 422
    first = http(Role.ADMIN, f"{path}/decision", body, key=same)
    again = http(Role.ADMIN, f"{path}/decision", body, key=same)
    other = http(
        Role.ADMIN, f"{path}/decision", body | {"customer_report": {"hidden_work": [0]}}, key=same
    )

    assert (first.status_code, first.json()) == (200, again.json())
    assert error_code(other) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert len(_rows(closing, complaint_id)) == 1
    assert http(Role.ADMIN, path).json()["shareable_files"] == []


# --- Who may read it ----------------------------------------------------------------------


def test_a_shared_file_opens_for_the_customer_only_when_the_job_is_finished(
    files: Files, closing: Closing, session_factory: Factory, org_b: World
) -> None:
    complaint_id = closing.at(C.IN_PROGRESS)
    shared = files.to_job(complaint_id, name="after.jpg").json()["id"]
    private = files.to_job(complaint_id, name="private.jpg").json()["id"]
    closing.submit(complaint_id, CONTENT)
    closing.play()
    closing.decide(
        AcceptReport,
        complaint_id,
        customer_report=ReportChoices(file_ids=frozenset({UUID(shared)})),
    )

    assert error_code(files.content(Role.CUSTOMER, shared)) == (404, "NOT_FOUND")
    closing.play()

    for preview in (True, False):
        assert files.content(Role.CUSTOMER, shared, preview=preview).status_code == 200
        assert files.content(Role.CUSTOMER, private, preview=preview).status_code == 404
    (report,) = _reports(files, Role.CUSTOMER, complaint_id)
    assert [file["id"] for file in report["files"]] == [shared]
    stranger, _ = _second_customer(session_factory, files.world)
    for other in (stranger, org_b.clerk[Role.CUSTOMER], org_b.clerk[Role.ADMIN]):
        assert error_code(files.content(other, shared)) == (404, "NOT_FOUND")


def test_who_reads_the_report(
    files: Files, closing: Closing, session_factory: Factory, org_b: World
) -> None:
    complaint_id = closing.at(C.AWAITING_CUSTOMER_CONFIRMATION)
    path = f"/api/v1/complaints/{complaint_id}/reports"

    assert error_code(call(files.app, files.clerk(Role.TECHNICIAN), path)) == (
        403,
        "PERMISSION_DENIED",
    )
    stranger, _ = _second_customer(session_factory, files.world)
    for other in (stranger, org_b.clerk[Role.CUSTOMER], org_b.clerk[Role.ADMIN]):
        assert error_code(call(files.app, other, path)) == (404, "NOT_FOUND")

    # A technician who is also a customer, of somebody else, sees the complaint of their job.
    technician = closing.intake.technician
    both = replace(
        technician,
        permissions=technician.permissions | closing.intake.customer.permissions,
        account_ids=frozenset({uuid4()}),
    )
    with pytest.raises(NotFoundError):
        ListCompletionReports(closing.uow).execute(both, complaint_id)
