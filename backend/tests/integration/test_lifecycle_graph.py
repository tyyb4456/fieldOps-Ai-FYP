"""The lifecycle graph moves complaints on (Phase 7, Part B; Doc 06 §5).

Every event comes twice (``Work.play``). Each test looks at the business records and at the
run: its status, its stage, and the key that it waits for.
"""

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.cancel import CancelComplaint
from app.application.information_requests.answer import CancelInformationRequest
from app.application.reviews.assignment_decisions import RejectAssignment
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.report_decisions import AcceptReport, RequestReportChanges
from app.application.workflow_runs.runs import STAND_IN_VERSION, StartWorkflowRun
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import WorkflowRun, WorkOrder
from app.workers.workflow import WorkflowEnvelope, wake_key
from app.workflows.executor import Outcome
from app.workflows.lifecycle import LIFECYCLE_VERSION, Stage, info_key, review_key, work_key
from tests.integration.test_intake import key, make_intake
from tests.integration.test_work import FIXED, INCOMPLETE, NOT_FIXED, Work
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
W = WorkOrderStatus
S = WorkflowExecutionStatus


@pytest.fixture
def work(session_factory: Factory, org_a: World) -> Work:
    return Work(make_intake(session_factory, org_a))


def _run(work: Work, complaint_id: UUID, number: int = 1) -> tuple[S, str | None, str | None]:
    run = work.run(complaint_id, number)
    return run.execution_status, run.current_stage, run.waiting_for


def _review_id(work: Work, complaint_id: UUID, approval_type: ApprovalType) -> UUID:
    return work.review(complaint_id, approval_type).id


def _handle(work: Work, complaint_id: UUID, event_type: str) -> Outcome | None:
    """Gives the first waiting event of this type to the workflow, and says what it did."""
    event = next(
        event
        for event in work.events()
        if event.event_type == event_type and event.payload.get("complaint_id") == str(complaint_id)
    )
    outcome = work.runtime.run(WorkflowEnvelope.of(event))
    work.done(event)
    return outcome


# --- The whole way ------------------------------------------------------------------------


def test_a_complaint_goes_the_whole_way_and_the_run_waits_at_each_decision(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()

    run = work.run(complaint_id)
    assert run.graph_version == LIFECYCLE_VERSION
    review = _review_id(work, complaint_id, ApprovalType.COMPLAINT_REVIEW)
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_HUMAN,
        Stage.COMPLAINT_REVIEW,
        f"review:{review}",
    )

    work.intake.decide(ApproveComplaint, complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)
    assignment_review = _review_id(work, complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_HUMAN,
        Stage.ASSIGNMENT_REVIEW,
        review_key(assignment_review),
    )

    work.assign(complaint_id)
    work.play()
    order = work.order(complaint_id).id
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_EXTERNAL_INPUT,
        Stage.TECHNICIAN_WORK,
        work_key(order),
    )

    work.start(complaint_id)
    work.submit(complaint_id, FIXED)
    work.play()
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_HUMAN,
        Stage.COMPLETION_REVIEW,
        work_key(order),
    )

    work.decide(AcceptReport, complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.AWAITING_CUSTOMER_CONFIRMATION, W.COMPLETED)
    run = work.run(complaint_id)
    assert (run.execution_status, run.current_stage, run.waiting_for) == (
        S.COMPLETED,
        Stage.ENDED,
        None,
    )
    assert run.finished_at is not None


def test_a_decision_before_the_run_starts_is_found_in_the_database(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.intake.decide(ApproveComplaint, complaint_id)

    assert _handle(work, complaint_id, "ComplaintCreated") is Outcome.STARTED
    # The run looked first, and did not wait for the event that had not come yet.
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)
    assert _handle(work, complaint_id, "ComplaintApproved") is Outcome.IGNORED_STALE


def test_a_rejected_complaint_ends_its_run(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    work.intake.decide(RejectComplaint, complaint_id)
    work.play()

    assert work.intake.row(complaint_id).status is C.REJECTED
    assert _run(work, complaint_id) == (S.COMPLETED, Stage.ENDED, None)
    with work.session_factory() as session:
        orders = session.scalars(select(WorkOrder).where(WorkOrder.complaint_id == complaint_id))
        assert orders.all() == []


# --- The customer's answer ----------------------------------------------------------------


def test_the_run_waits_for_the_customer_and_then_for_the_new_review(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    work.intake.decide(RequestComplaintChanges, complaint_id, "Which room?")
    work.play()
    question = work.question(complaint_id).id
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_EXTERNAL_INPUT,
        Stage.AWAITING_CUSTOMER_INFO,
        info_key(question),
    )

    work.intake.answer(question)
    work.play()
    new_review = _review_id(work, complaint_id, ApprovalType.COMPLAINT_REVIEW)
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_HUMAN,
        Stage.COMPLAINT_REVIEW,
        review_key(new_review),
    )

    work.intake.decide(ApproveComplaint, complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)


def test_a_cancelled_question_gives_the_complaint_back_to_the_review(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.intake.decide(RequestComplaintChanges, complaint_id, "Which room?")
    work.play()
    question = work.question(complaint_id).id

    CancelInformationRequest(work.uow).execute(
        work.admin, question, reason="I found it myself.", idempotency_key=key()
    )
    assert _handle(work, complaint_id, "InformationRequestCancelled") is Outcome.RESUMED
    work.play()

    new_review = _review_id(work, complaint_id, ApprovalType.COMPLAINT_REVIEW)
    assert _run(work, complaint_id)[2] == review_key(new_review)


# --- Assignment ---------------------------------------------------------------------------


def test_a_rejected_assignment_gets_a_new_review(work: Work) -> None:
    complaint_id = work.approved()
    first = _review_id(work, complaint_id, ApprovalType.ASSIGNMENT_REVIEW)

    work.decide(RejectAssignment, complaint_id, "Somebody closer, please.")
    work.play()

    second = _review_id(work, complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
    assert second != first
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)
    assert _run(work, complaint_id)[2] == review_key(second)
    work.assign(complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.ASSIGNED, W.ASSIGNED)


@pytest.mark.parametrize("when", ["assigned", "started"])
def test_a_released_technician_leads_to_a_new_assignment_review(work: Work, when: str) -> None:
    complaint_id = work.assigned() if when == "assigned" else work.started()
    first = _review_id(work, complaint_id, ApprovalType.ASSIGNMENT_REVIEW)

    work.release(complaint_id)
    work.play()

    second = _review_id(work, complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
    assert second != first
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_HUMAN,
        Stage.ASSIGNMENT_REVIEW,
        review_key(second),
    )


# --- The report ---------------------------------------------------------------------------


def test_a_report_with_gaps_is_completed_through_a_question(work: Work) -> None:
    complaint_id = work.reported(INCOMPLETE)
    order = work.order(complaint_id).id
    question = work.question(complaint_id)
    assert question.kind is InformationRequestKind.COMPLETION_DETAILS
    assert _run(work, complaint_id) == (
        S.WAITING_FOR_EXTERNAL_INPUT,
        Stage.COMPLETION_REVIEW,
        work_key(order),
    )

    work.intake.answer(
        question.id,
        actor=work.technician,
        answers={"observations": "It drains.", "outcome": "fixed"},
    )
    work.play()
    assert work.status(complaint_id) == (C.PENDING_REPORT_REVIEW, W.PENDING_REPORT_REVIEW)
    assert _run(work, complaint_id)[0] is S.WAITING_FOR_HUMAN

    work.decide(AcceptReport, complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.AWAITING_CUSTOMER_CONFIRMATION, W.COMPLETED)
    assert _run(work, complaint_id)[0] is S.COMPLETED


def test_a_report_that_needs_changes_goes_back_to_the_technician(work: Work) -> None:
    complaint_id = work.reported()
    work.decide(RequestReportChanges, complaint_id, "Add a photo of the drain.")
    work.play()
    assert work.status(complaint_id) == (C.IN_PROGRESS, W.IN_PROGRESS)
    assert _run(work, complaint_id)[0] is S.WAITING_FOR_EXTERNAL_INPUT

    question = work.question(complaint_id)
    assert question.kind is InformationRequestKind.REPORT_CORRECTION
    work.intake.answer(
        question.id, actor=work.technician, answers={"observations": "The drain is clean."}
    )
    work.play()
    assert work.status(complaint_id) == (C.PENDING_REPORT_REVIEW, W.PENDING_REPORT_REVIEW)
    work.decide(AcceptReport, complaint_id)
    work.play()
    assert _run(work, complaint_id)[0] is S.COMPLETED


def test_a_report_that_says_not_fixed_waits_for_the_admin(work: Work) -> None:
    complaint_id = work.reported(NOT_FIXED)

    assert _run(work, complaint_id)[0] is S.WAITING_FOR_HUMAN
    work.release(complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)


# --- Cancellation -------------------------------------------------------------------------


def _cancel(work: Work, complaint_id: UUID) -> None:
    CancelComplaint(work.uow).execute(
        work.customer,
        complaint_id,
        reason="The customer bought a new one.",
        expected_version=work.intake.row(complaint_id).version,
        idempotency_key=key(),
    )


@pytest.mark.parametrize("where", ["not_started", "review", "question", "assignment"])
def test_a_cancelled_complaint_ends_its_run_wherever_it_waits(work: Work, where: str) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    if where != "not_started":
        if where == "question":
            work.intake.decide(RequestComplaintChanges, complaint_id, "Which room?")
        elif where == "assignment":
            work.intake.decide(ApproveComplaint, complaint_id)
        work.play()
        assert _run(work, complaint_id)[0] in (S.WAITING_FOR_HUMAN, S.WAITING_FOR_EXTERNAL_INPUT)

    _cancel(work, complaint_id)
    work.play()

    assert work.intake.row(complaint_id).status is C.CANCELLED
    if where == "not_started":
        # A pass that is over before it began gets no run (``StartWorkflowRun``).
        with work.session_factory() as session:
            runs = session.scalars(
                select(WorkflowRun).where(WorkflowRun.complaint_id == complaint_id)
            )
            assert runs.all() == []
    else:
        assert _run(work, complaint_id) == (S.CANCELLED, Stage.ENDED, None)


def test_a_cancelled_run_ignores_later_events(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    _cancel(work, complaint_id)

    assert _handle(work, complaint_id, "ComplaintCancelled") is Outcome.RESUMED
    assert _run(work, complaint_id)[0] is S.CANCELLED
    before = work.intake.counts()
    work.play()
    assert work.intake.counts() == before


# --- Reopening ----------------------------------------------------------------------------


def test_a_reopened_complaint_starts_a_second_run_on_the_graph(work: Work) -> None:
    complaint_id = work.finished()
    first_order = work.order(complaint_id).id
    question = work.question(complaint_id)
    assert question.kind is InformationRequestKind.RESOLUTION_CONFIRMATION

    work.intake.answer(question.id, answers={"outcome": "not_fixed", "comment": "It leaks again."})
    work.play()

    assert work.intake.row(complaint_id).status is C.PENDING_ADMIN_REVIEW
    assert work.run(complaint_id, 1).execution_status is S.COMPLETED
    second = work.run(complaint_id, 2)
    assert second.graph_version == LIFECYCLE_VERSION
    reopen = _review_id(work, complaint_id, ApprovalType.COMPLAINT_REVIEW)
    assert _run(work, complaint_id, 2) == (
        S.WAITING_FOR_HUMAN,
        Stage.COMPLAINT_REVIEW,
        review_key(reopen),
    )

    work.intake.decide(ApproveComplaint, complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)
    assert work.order(complaint_id).id != first_order


# --- The stand-in -------------------------------------------------------------------------


def test_a_run_that_started_on_the_stand_in_finishes_on_it(work: Work) -> None:
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    # As if it had started before the graph existed.
    StartWorkflowRun(work.uow).execute(
        work.workflow, complaint_id, 1, graph_version=STAND_IN_VERSION
    )
    work.intake.decide(ApproveComplaint, complaint_id)
    # The stand-in's steps run in the worker; the graph gets nothing.
    assert _handle(work, complaint_id, "ComplaintCreated") is None
    work.play()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)

    work.assign(complaint_id)
    work.start(complaint_id)
    work.submit(complaint_id, FIXED)
    work.play()
    work.decide(AcceptReport, complaint_id)
    work.play()

    assert work.status(complaint_id) == (C.AWAITING_CUSTOMER_CONFIRMATION, W.COMPLETED)
    run = work.run(complaint_id)
    assert (run.graph_version, run.execution_status) == (STAND_IN_VERSION, S.COMPLETED)


# --- Which wait an event ends -------------------------------------------------------------


def test_each_event_wakes_only_its_own_wait() -> None:
    review, order, question = "r-1", "w-1", "q-1"
    by_review = {"review_id": review, "work_order_id": order}
    assert wake_key("ComplaintApproved", by_review) == review_key(review)
    assert wake_key("AssignmentRejected", by_review) == review_key(review)
    assert wake_key("CompletionSubmitted", by_review) == work_key(order)
    assert wake_key("ReportAccepted", by_review) == work_key(order)
    assert wake_key("AssignmentReleased", {"work_order_id": order}) == work_key(order)
    asked = {"review_id": review, "work_order_id": order, "information_request_id": question}
    clarification = {**asked, "kind": InformationRequestKind.COMPLAINT_CLARIFICATION.value}
    correction = {**asked, "kind": InformationRequestKind.REPORT_CORRECTION.value}
    details = {**asked, "kind": InformationRequestKind.COMPLETION_DETAILS.value}
    resolution = {**asked, "kind": InformationRequestKind.RESOLUTION_CONFIRMATION.value}
    assert wake_key("InformationRequested", clarification) == review_key(review)
    assert wake_key("InformationRequested", correction) == work_key(order)
    assert wake_key("InformationRequested", details) is None
    assert wake_key("InformationRequestAnswered", clarification) == info_key(question)
    assert wake_key("InformationRequestAnswered", details) == work_key(order)
    assert wake_key("InformationRequestAnswered", resolution) is None
    assert wake_key("InformationRequestCancelled", clarification) == info_key(question)
    assert wake_key("WorkStarted", by_review) is None
