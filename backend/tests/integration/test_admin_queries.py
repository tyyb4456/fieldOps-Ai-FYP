"""The admin's operational questions (Doc 09 §13.1, §25.1, ADR 0012), as use cases and over HTTP.

Every number comes from the records. Only admins get answers, and only about their organization.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.update import ComplaintCorrection, UpdateComplaint
from app.application.operations.ports import ComplaintOrder, OperationsFilter
from app.application.operations.queries import (
    BlockedReason,
    GetComplaintInvestigation,
    GetComplaintStatistics,
    GetOperationalComplaint,
    GetTechnicianRecommendations,
    ListActiveWorkOrders,
    ListBlockedComplaints,
    ListOperationalComplaints,
    ListOverdueComplaints,
    ListUnassignedComplaints,
)
from app.application.reviews.assignment_decisions import RejectAssignment
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.common.exceptions import InvalidInputError, NotFoundError, PermissionDeniedError
from app.domain.approvals.enums import ApprovalStatus
from app.domain.complaints.enums import CancelReason, ComplaintStatus, Priority, Severity
from app.domain.lifecycle import FINISHED
from app.domain.organizations.enums import Role
from app.domain.technicians.enums import TechnicianStatus
from app.domain.work_orders.enums import BlockerReason, WorkOrderStatus
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import Complaint, ComplaintStatusHistory, WorkflowRun
from tests.integration.signin import error_code
from tests.integration.test_intake import Http, make_intake
from tests.integration.test_work import Work
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus


@pytest.fixture
def work(session_factory: Factory, org_a: World) -> Work:
    return Work(make_intake(session_factory, org_a))


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def waited(work: Work, complaint_id: UUID, hours: int) -> None:
    """As if it had had its status for so long."""
    work.intake.set(complaint_id, status_changed_at=datetime.now(UTC) - timedelta(hours=hours))


def references(found: Any) -> list[str]:
    return [one.reference for one in found]


def reference(work: Work, complaint_id: UUID) -> str:
    return work.intake.row(complaint_id).reference


# --- When a complaint got its status ----------------------------------------------------------


def test_the_time_of_the_status_changes_only_with_the_status(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    created = work.intake.row(complaint_id)
    assert created.status_changed_at == created.created_at

    UpdateComplaint(work.uow).execute(
        work.admin,
        complaint_id,
        ComplaintCorrection(expected_version=created.version, priority=Priority.HIGH),
    )
    assert work.intake.row(complaint_id).status_changed_at == created.status_changed_at

    work.intake.decide(ApproveComplaint, complaint_id)
    approved = work.intake.row(complaint_id)
    assert approved.status_changed_at > created.status_changed_at
    with work.session_factory() as session:
        newest = session.scalar(
            select(func.max(ComplaintStatusHistory.created_at)).where(
                ComplaintStatusHistory.complaint_id == complaint_id
            )
        )
    # In the same transaction as the history row, which has the clock time.
    assert newest is not None
    assert timedelta(0) <= newest - approved.status_changed_at < timedelta(seconds=5)


# --- Lists ----------------------------------------------------------------------------------


def test_unassigned_complaints_wait_for_a_technician(work: Work) -> None:
    waiting = work.approved()
    later = work.approved()
    assigned = work.assigned()
    waited(work, later, 30)

    found = ListUnassignedComplaints(work.uow).execute(work.admin, limit=50)

    assert references(found)[:2] == [reference(work, later), reference(work, waiting)]
    assert reference(work, assigned) not in references(found)
    first = found[0]
    assert (first.status, first.technician_name) == (C.PENDING_ASSIGNMENT_APPROVAL, None)
    assert first.work_order_reference == work.order(later).reference


def test_overdue_means_too_long_in_the_same_status(work: Work) -> None:
    old = work.intake.create(confirm_not_duplicate=True).complaint_id
    new = work.intake.create(confirm_not_duplicate=True).complaint_id
    finished = work.intake.create(confirm_not_duplicate=True).complaint_id
    waited(work, old, 50)
    work.intake.set(
        finished,
        status=C.CANCELLED,
        cancelled_at=datetime.now(UTC),
        cancel_reason_code=CancelReason.ADMIN_DECISION,
    )
    waited(work, finished, 100)
    overdue = ListOverdueComplaints(work.uow)

    found = references(overdue.execute(work.admin, hours=48, limit=50))
    assert reference(work, old) in found
    assert reference(work, new) not in found
    assert reference(work, finished) not in found
    assert reference(work, old) not in references(overdue.execute(work.admin, hours=60, limit=50))
    assert reference(work, old) in references(
        overdue.execute(work.admin, hours=48, status=C.PENDING_ADMIN_REVIEW, limit=50)
    )
    assert not overdue.execute(work.admin, hours=48, status=C.ASSIGNED, limit=50)
    for wrong in ({"hours": 0}, {"hours": 721}, {"status": C.COMPLETED}):
        with pytest.raises(InvalidInputError):
            overdue.execute(work.admin, limit=10, **wrong)


def test_the_list_filters_and_pages_through_everything(work: Work) -> None:
    made = [
        work.intake.create(confirm_not_duplicate=True, severity=Severity.SAFETY_RISK).complaint_id
        for _ in range(3)
    ]
    for hours, complaint_id in zip((10, 30, 20), made, strict=True):
        waited(work, complaint_id, hours)
    listing = ListOperationalComplaints(work.uow)
    wanted = OperationsFilter(severity=Severity.SAFETY_RISK, order=ComplaintOrder.LONGEST_WAITING)

    first = listing.execute(work.admin, wanted, limit=2)
    rest = listing.execute(work.admin, wanted, after_id=first[-1].id, limit=10)

    assert references([*first, *rest]) == [reference(work, made[i]) for i in (1, 2, 0)]
    newest = listing.execute(work.admin, OperationsFilter(severity=Severity.SAFETY_RISK), limit=10)
    assert references(newest) == [reference(work, made[i]) for i in (2, 1, 0)]
    by_word = listing.execute(work.admin, OperationsFilter(text=reference(work, made[0])), limit=10)
    assert reference(work, made[0]) in references(by_word)


def test_the_statistics_count_the_records(work: Work) -> None:
    statistics = GetComplaintStatistics(work.uow)
    before = statistics.execute(work.admin, days=7)
    work.intake.create(confirm_not_duplicate=True, severity=Severity.SAFETY_RISK)
    rejected = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.intake.decide(RejectComplaint, rejected)

    after = statistics.execute(work.admin, days=7)

    assert set(after.open_by_status) == {s for s in C if s not in FINISHED}
    assert set(after.open_by_priority) == set(Priority)
    assert set(after.open_by_severity) == {*Severity, None}
    assert after.reported - before.reported == 2
    assert after.rejected - before.rejected == 1
    assert (
        after.open_by_status[C.PENDING_ADMIN_REVIEW] - before.open_by_status[C.PENDING_ADMIN_REVIEW]
        == 1
    )
    assert (
        after.open_by_severity[Severity.SAFETY_RISK] - before.open_by_severity[Severity.SAFETY_RISK]
        == 1
    )
    with work.session_factory() as session:
        open_ = session.scalar(
            select(func.count())
            .select_from(Complaint)
            .where(
                Complaint.organization_id == work.world.organization_id,
                Complaint.status.not_in(FINISHED),
            )
        )
    assert sum(after.open_by_status.values()) == open_
    for days in (0, 91):
        with pytest.raises(InvalidInputError):
            statistics.execute(work.admin, days=days)


def test_active_work_orders_with_their_technician(work: Work) -> None:
    assigned = work.assigned()
    started = work.started()
    work.approved()  # Nobody has its job yet.
    jobs = ListActiveWorkOrders(work.uow)

    found = jobs.execute(work.admin, limit=50)

    by_complaint = {one.complaint_id: one for one in found}
    assert by_complaint[assigned].status is WorkOrderStatus.ASSIGNED
    assert by_complaint[started].status is WorkOrderStatus.IN_PROGRESS
    assert all(one.technician_id == work.technician_id for one in found)
    assert {one.complaint_id for one in found} == {assigned, started}
    assert jobs.execute(work.admin, technician_id=uuid4(), limit=50) == []
    assert [
        one.complaint_id
        for one in jobs.execute(work.admin, status=WorkOrderStatus.IN_PROGRESS, limit=50)
    ] == [started]
    with pytest.raises(InvalidInputError):
        jobs.execute(work.admin, status=WorkOrderStatus.COMPLETED, limit=10)


def test_blocked_complaints_say_why(work: Work) -> None:
    asked = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.intake.decide(RequestComplaintChanges, asked, "Which room?")
    waited(work, asked, 72)
    failed = work.approved()
    with work.session_factory.begin() as session:
        run = session.scalars(select(WorkflowRun).where(WorkflowRun.complaint_id == failed)).one()
        run.execution_status = WorkflowExecutionStatus.FAILED
        run.last_error_code = "UNEXPECTED_LIFECYCLE_STATE"
    stuck = work.started()
    blocker = work.block(stuck, "The new seal is missing.")
    work.change_technician(status=TechnicianStatus.INACTIVE)
    nobody = work.approved()

    found = {
        one.complaint.id: one
        for one in ListBlockedComplaints(work.uow).execute(work.admin, hours=48, limit=50)
    }

    assert found[asked].why is BlockedReason.WAITING_FOR_CUSTOMER
    assert (found[failed].why, found[failed].error_code) == (
        BlockedReason.WORKFLOW_FAILED,
        "UNEXPECTED_LIFECYCLE_STATE",
    )
    assert found[nobody].why is BlockedReason.NOBODY_ELIGIBLE
    one = found[stuck]
    assert (one.why, one.since) == (BlockedReason.TECHNICIAN_BLOCKED, blocker.reported_at)
    assert one.complaint.blocker is not None
    assert (one.complaint.blocker.reason, one.complaint.blocker.description) == (
        BlockerReason.PART_MISSING,
        "The new seal is missing.",
    )
    work.go_on(stuck, blocker.id)
    after = ListBlockedComplaints(work.uow).execute(work.admin, hours=48, limit=50)
    assert stuck not in {one.complaint.id for one in after}
    assert GetOperationalComplaint(work.uow).execute(work.admin, stuck).blocker is None
    shorter = ListBlockedComplaints(work.uow).execute(work.admin, hours=100, limit=50)
    assert asked not in {one.complaint.id for one in shorter}
    assert len(ListBlockedComplaints(work.uow).execute(work.admin, limit=1)) == 1


# --- One complaint --------------------------------------------------------------------------


def test_the_ranking_of_now_and_the_record_of_the_workflow(work: Work) -> None:
    complaint_id = work.approved()

    found = GetTechnicianRecommendations(work.uow).execute(work.admin, complaint_id)

    assert found.work_order is not None and found.technicians is not None
    assert found.work_order.id == work.order(complaint_id).id
    assert [(one.technician_id, one.rank) for one in found.ranking] == [(work.technician_id, 1)]
    assert found.review is not None
    assert (found.review.status, found.review.attempt) == (ApprovalStatus.PENDING, 1)
    assert found.recommendation is not None
    assert [one.technician_id for one in found.recommendation.candidates] == [work.technician_id]
    assert found.investigation is not None
    assert GetComplaintInvestigation(work.uow).execute(work.admin, complaint_id) == (
        found.investigation
    )

    work.decide(RejectAssignment, complaint_id)
    work.play()
    again = GetTechnicianRecommendations(work.uow).execute(work.admin, complaint_id)
    assert again.review is not None and again.review.attempt == 2


def test_without_a_job_nobody_is_recommended(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    found = GetTechnicianRecommendations(work.uow).execute(work.admin, complaint_id)
    assert (found.work_order, found.technicians, found.ranking, found.review) == (
        None,
        None,
        (),
        None,
    )
    assert GetComplaintInvestigation(work.uow).execute(work.admin, complaint_id) is None


def test_one_complaint_as_the_lists_show_it(work: Work) -> None:
    complaint_id = work.assigned()
    found = GetOperationalComplaint(work.uow).execute(work.admin, complaint_id)
    assert (found.status, found.work_order_reference) == (
        C.ASSIGNED,
        work.order(complaint_id).reference,
    )
    assert found.technician_name is not None
    with pytest.raises(NotFoundError):
        GetOperationalComplaint(work.uow).execute(work.admin, uuid4())


# --- Who may ask ----------------------------------------------------------------------------


def _every_question(work: Work, complaint_id: UUID) -> list[Any]:
    return [
        lambda actor: ListOperationalComplaints(work.uow).execute(
            actor, OperationsFilter(), limit=5
        ),
        lambda actor: ListUnassignedComplaints(work.uow).execute(actor, limit=5),
        lambda actor: ListOverdueComplaints(work.uow).execute(actor, limit=5),
        lambda actor: ListBlockedComplaints(work.uow).execute(actor, limit=5),
        lambda actor: GetComplaintStatistics(work.uow).execute(actor),
        lambda actor: ListActiveWorkOrders(work.uow).execute(actor, limit=5),
        lambda actor: GetTechnicianRecommendations(work.uow).execute(actor, complaint_id),
        lambda actor: GetComplaintInvestigation(work.uow).execute(actor, complaint_id),
        lambda actor: GetOperationalComplaint(work.uow).execute(actor, complaint_id),
    ]


def test_only_admins_ask(work: Work) -> None:
    complaint_id = work.assigned()
    for question in _every_question(work, complaint_id):
        for actor in (work.customer, work.technician):
            with pytest.raises(PermissionDeniedError):
                question(actor)


def test_nothing_of_another_organization(work: Work, org_b: World) -> None:
    complaint_id = work.assigned()
    work.approved()
    other = org_b.person(Role.ADMIN)
    for question in _every_question(work, complaint_id)[:6]:
        found = question(other)
        listed = getattr(found, "open_by_status", None)
        if listed is not None:
            continue
        ids = {getattr(one, "complaint_id", None) or getattr(one, "id", None) for one in found}
        ids |= {getattr(getattr(one, "complaint", None), "id", None) for one in found}
        assert complaint_id not in ids
    for question in _every_question(work, complaint_id)[6:]:
        with pytest.raises(NotFoundError):
            question(other)


# --- Over HTTP ------------------------------------------------------------------------------


def test_the_endpoints(http: Http, work: Work) -> None:
    complaint_id = work.approved()
    waited(work, complaint_id, 60)

    listed = http(Role.ADMIN, "/admin/complaints?status=pending_assignment_approval&limit=100")
    assert listed.status_code == 200
    assert str(complaint_id) in {one["complaint_id"] for one in listed.json()["items"]}
    unassigned = http(Role.ADMIN, "/admin/complaints/unassigned").json()
    assert unassigned["items"][0]["complaint_id"] == str(complaint_id)
    overdue = http(Role.ADMIN, "/admin/complaints/overdue?hours=48").json()
    assert str(complaint_id) in {one["complaint_id"] for one in overdue["items"]}
    assert http(Role.ADMIN, "/admin/complaints?overdue_hours=48&sort=longest_waiting").json()[
        "items"
    ][0]["complaint_id"] == str(complaint_id)
    statistics = http(Role.ADMIN, "/admin/complaints/statistics?days=30").json()
    assert statistics["days"] == 30
    assert set(statistics["open_by_severity"]) == {*Severity, "not_given"}
    assert http(Role.ADMIN, "/admin/complaints/blocked").status_code == 200
    assert http(Role.ADMIN, "/admin/work-orders").status_code == 200

    recommended = http(Role.ADMIN, f"/complaints/{complaint_id}/technician-recommendations")
    body = recommended.json()
    assert body["work_order_reference"] == work.order(complaint_id).reference
    (first,) = body["technicians"]["eligible"]
    assert (first["technician_id"], first["rank"]) == (str(work.technician_id), 1)
    assert body["review"]["attempt"] == {"number": 1, "of": 3}
    assert body["recommendation"]["candidates"][0]["rank"] == 1
    assert body["investigation"]["status"] == "plain"

    paths = [
        "/admin/complaints",
        "/admin/complaints/unassigned",
        "/admin/complaints/overdue",
        "/admin/complaints/blocked",
        "/admin/complaints/statistics",
        "/admin/work-orders",
        f"/complaints/{complaint_id}/technician-recommendations",
    ]
    for path in paths:
        for role in (Role.CUSTOMER, Role.TECHNICIAN):
            assert error_code(http(role, path)) == (403, "PERMISSION_DENIED"), path
    assert error_code(http(Role.ADMIN, f"/complaints/{uuid4()}/technician-recommendations")) == (
        404,
        "NOT_FOUND",
    )
    assert http(Role.ADMIN, "/admin/complaints/overdue?hours=0").status_code == 422
