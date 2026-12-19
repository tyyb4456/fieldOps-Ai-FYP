"""The end of a complaint: confirm, automatic close, reopen, cancel (Doc 12, Phase 3, Part D)."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.cancel import (
    CancelComplaint,
    CancelComplaintByAdmin,
    CancelOutcome,
    CancelResult,
    MarkComplaintDuplicate,
)
from app.application.complaints.closing import CLOSED_WITHOUT_ANSWER, COMPLAINT_WAS_CANCELLED
from app.application.complaints.notes import AddComplaintNote
from app.application.complaints.read import ComplaintDetails, GetComplaint, GetComplaintTimeline
from app.application.complaints.resolution import (
    CompleteComplaintByTimeout,
    ConfirmResolution,
    ReopenComplaint,
)
from app.application.context import ActorContext
from app.application.information_requests.answer import (
    CancelInformationRequest,
    ListInformationRequests,
)
from app.application.reviews.cancellation_decisions import ApproveCancellation, RejectCancellation
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.decisions import DecisionInput, DecisionResult
from app.application.reviews.read import GetReview
from app.application.reviews.report_decisions import AcceptReport
from app.application.work_orders.read import GetWorkOrder
from app.application.work_orders.technician import WORK_IS_FINISHED
from app.application.work_orders.workflow import CreateWorkOrder
from app.application.workflow_runs.runs import StartWorkflowRun
from app.commands.__main__ import run
from app.commands.closing import close_unconfirmed, closing_actor
from app.common.exceptions import (
    CancellationAlreadyRequestedError,
    ComplaintStateError,
    IdempotencyKeyReusedError,
    InformationRequestNotOpenError,
    InvalidInputError,
    MissingFieldsError,
    NotFoundError,
    PermissionDeniedError,
    PossibleDuplicateError,
    ReopenWindowClosedError,
    ReviewNotPendingError,
    StaleVersionError,
)
from app.common.types import ActorType
from app.config import Settings
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, ReviewKind
from app.domain.complaints.enums import (
    CancelReason,
    ClosedBy,
    ComplaintStatus,
    RelationKind,
)
from app.domain.complaints.rules import ComplaintAction
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.lifecycle import BEFORE_WORK, DURING_WORK, FINISHED
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import AssignmentStatus, CompletionOutcome, WorkOrderStatus
from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind
from app.infrastructure.database.models import (
    ApprovalRequest,
    Complaint,
    ComplaintNote,
    CustomerAccount,
    InformationRequest,
    Organization,
    TechnicianAssignment,
    WorkflowRun,
    WorkOrder,
)
from app.infrastructure.outbox.writer import SqlOutbox
from tests.integration.signin import error_code
from tests.integration.test_intake import Http, key, make_intake, together
from tests.integration.test_work import INCOMPLETE, NOT_FIXED, Work
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
W = WorkOrderStatus
FIXED = CompletionOutcome.FIXED
STILL_BROKEN = CompletionOutcome.NOT_FIXED
DAY = timedelta(days=1)


class Closing(Work):
    """One step of the customer, or of the admin who answers them."""

    def _options(self, complaint_id: UUID, options: dict[str, Any]) -> dict[str, Any]:
        return {
            "expected_version": options.get("version", self.intake.row(complaint_id).version),
            "idempotency_key": options.get("key", key()),
        }

    def confirm(
        self, complaint_id: UUID, outcome: CompletionOutcome = FIXED, **options: Any
    ) -> Any:
        return ConfirmResolution(self.uow).execute(
            options.get("actor", self.customer),
            complaint_id,
            outcome,
            comment=options.get("comment"),
            **self._options(complaint_id, options),
        )

    def reopen(self, complaint_id: UUID, **options: Any) -> Any:
        return ReopenComplaint(self.uow).execute(
            options.get("actor", self.customer),
            complaint_id,
            reason=options.get("reason", "It leaks again."),
            **self._options(complaint_id, options),
        )

    def cancel(self, complaint_id: UUID, **options: Any) -> CancelResult:
        return CancelComplaint(self.uow).execute(
            options.get("actor", self.customer),
            complaint_id,
            reason=options.get("reason", "We bought a new one."),
            **self._options(complaint_id, options),
        )

    def admin_cancel(self, complaint_id: UUID, **options: Any) -> CancelResult:
        return CancelComplaintByAdmin(self.uow).execute(
            options.get("actor", self.admin),
            complaint_id,
            reason=options.get("reason", "The building is closed."),
            **self._options(complaint_id, options),
        )

    def duplicate(self, complaint_id: UUID, of: UUID, **options: Any) -> CancelResult:
        return MarkComplaintDuplicate(self.uow).execute(
            options.get("actor", self.admin),
            complaint_id,
            duplicate_of=of,
            reason=options.get("reason"),
            **self._options(complaint_id, options),
        )

    def add_note(self, complaint_id: UUID, body: str = "It hums.", **options: Any) -> Any:
        return AddComplaintNote(self.uow).execute(
            options.get("actor", self.customer),
            complaint_id,
            body,
            evidence_ids=options.get("evidence_ids", ()),
            idempotency_key=options.get("key", key()),
        )

    def answer_cancellation(
        self, use_case: Any, complaint_id: UUID, comment: str | None = "As you wish.", **more: Any
    ) -> DecisionResult:
        review = self.review(complaint_id, ApprovalType.CANCELLATION_REQUEST)
        result: DecisionResult = use_case(self.uow).execute(
            more.get("actor", self.admin),
            DecisionInput(
                review_id=review.id,
                expected_version=more.get("version", review.version),
                comment=comment,
            ),
            idempotency_key=more.get("key", key()),
        )
        return result

    def time_out(self, complaint_id: UUID, *, after: timedelta = 8 * DAY) -> bool:
        return CompleteComplaintByTimeout(self.uow).execute(
            closing_actor(self.world.organization_id),
            self.question(complaint_id).id,
            now=datetime.now(UTC) + after,
        )

    def completed(self) -> UUID:
        complaint_id = self.finished()
        self.confirm(complaint_id)
        self.play()
        return complaint_id

    def second_pass(self, complaint_id: UUID) -> None:
        """From the reopen review to the question "Is it fixed?"."""
        self.intake.decide(ApproveComplaint, complaint_id)
        self.play()
        self.assign(complaint_id)
        self.start(complaint_id)
        self.submit(complaint_id)
        self.decide(AcceptReport, complaint_id)
        self.play()

    def at(self, status: ComplaintStatus) -> UUID:
        """A complaint that came to this status in the normal way."""
        intake = self.intake
        match status:
            case C.PENDING_ADMIN_REVIEW:
                return intake.create(confirm_not_duplicate=True).complaint_id
            case C.AWAITING_CUSTOMER_INFO | C.REJECTED | C.APPROVED:
                complaint_id = self.at(C.PENDING_ADMIN_REVIEW)
                decision = {
                    C.AWAITING_CUSTOMER_INFO: RequestComplaintChanges,
                    C.REJECTED: RejectComplaint,
                    C.APPROVED: ApproveComplaint,
                }[status]
                intake.decide(decision, complaint_id)
                return complaint_id
            case C.INVESTIGATION_IN_PROGRESS:
                # The graph would go on to the assignment review, so the step is taken by hand,
                # and this complaint gets no run.
                complaint_id = self.at(C.APPROVED)
                for event in self.events():
                    if event.payload.get("complaint_id") == str(complaint_id):
                        self.done(event)
                CreateWorkOrder(self.uow).execute(
                    self.workflow, complaint_id, idempotency_key=key()
                )
                return complaint_id
            case C.PENDING_ASSIGNMENT_APPROVAL:
                return self.approved()
            case C.ASSIGNED:
                return self.assigned()
            case C.IN_PROGRESS:
                return self.started()
            case C.AWAITING_COMPLETION_DETAILS:
                return self.reported(INCOMPLETE)
            case C.PENDING_REPORT_REVIEW:
                return self.reported()
            case C.AWAITING_CUSTOMER_CONFIRMATION:
                return self.finished()
            case C.COMPLETED:
                return self.completed()
            case C.CANCELLED:
                complaint_id = self.at(C.PENDING_ADMIN_REVIEW)
                self.cancel(complaint_id)
                return complaint_id

    # --- Looking --------------------------------------------------------------------------

    def complaint_status(self, complaint_id: UUID) -> ComplaintStatus:
        return self.intake.row(complaint_id).status

    def details(self, complaint_id: UUID, actor: ActorContext | None = None) -> ComplaintDetails:
        return GetComplaint(self.uow).execute(actor or self.customer, complaint_id)

    def runs(self, complaint_id: UUID) -> list[tuple[int, str, str]]:
        with self.session_factory() as session:
            rows = session.scalars(
                select(WorkflowRun)
                .where(WorkflowRun.complaint_id == complaint_id)
                .order_by(WorkflowRun.run_number)
            )
            return [(row.run_number, row.run_kind, row.execution_status) for row in rows]

    def orders(self, complaint_id: UUID) -> list[WorkOrder]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(WorkOrder)
                    .where(WorkOrder.complaint_id == complaint_id)
                    .order_by(WorkOrder.created_at)
                )
            )

    def still_open(self, complaint_id: UUID) -> list[Any]:
        """Everything that still waits for someone."""
        with self.session_factory() as session:
            reviews = session.scalars(
                select(ApprovalRequest).where(
                    ApprovalRequest.complaint_id == complaint_id,
                    ApprovalRequest.status == ApprovalStatus.PENDING,
                )
            ).all()
            questions = session.scalars(
                select(InformationRequest).where(
                    InformationRequest.complaint_id == complaint_id,
                    InformationRequest.status == InformationRequestStatus.OPEN,
                )
            ).all()
            orders = session.scalars(
                select(WorkOrder).where(
                    WorkOrder.complaint_id == complaint_id,
                    WorkOrder.status.not_in([W.COMPLETED, W.CANCELLED]),
                )
            ).all()
            assignments = session.scalars(
                select(TechnicianAssignment)
                .join(WorkOrder, WorkOrder.id == TechnicianAssignment.work_order_id)
                .where(
                    WorkOrder.complaint_id == complaint_id,
                    TechnicianAssignment.status.in_(
                        [AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE]
                    ),
                )
            ).all()
            return [*reviews, *questions, *orders, *assignments]


@pytest.fixture
def closing(session_factory: Factory, org_a: World) -> Closing:
    return Closing(make_intake(session_factory, org_a))


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def _names(results: list[Any]) -> list[str]:
    return sorted(type(result).__name__ for result in results)


# --- The whole way ------------------------------------------------------------------------


def test_the_whole_lifecycle_without_a_model(closing: Closing) -> None:
    """The exit criterion of Phase 3: only use cases and the stand-in workflow."""
    complaint_id = closing.completed()

    steps = [new for _, new in closing.intake.history(complaint_id)]
    assert steps == [
        C.PENDING_ADMIN_REVIEW,
        C.APPROVED,
        C.INVESTIGATION_IN_PROGRESS,
        C.PENDING_ASSIGNMENT_APPROVAL,
        C.ASSIGNED,
        C.IN_PROGRESS,
        C.PENDING_REPORT_REVIEW,
        C.AWAITING_CUSTOMER_CONFIRMATION,
        C.COMPLETED,
    ]
    complaint = closing.intake.row(complaint_id)
    assert (complaint.closed_by, complaint.completed_at is None) == (ClosedBy.CUSTOMER, False)
    assert closing.still_open(complaint_id) == []
    assert closing.runs(complaint_id) == [
        (1, WorkflowRunKind.INITIAL, WorkflowExecutionStatus.COMPLETED)
    ]
    assert closing.intake.events(complaint_id)[-2:] == [
        "ComplaintCompleted",
        "InformationRequestAnswered",
    ]


def test_not_fixed_leads_to_a_second_run_and_a_second_work_order(closing: Closing) -> None:
    complaint_id = closing.finished()

    result = closing.confirm(complaint_id, STILL_BROKEN, comment="It leaks again.")

    assert result.status is C.PENDING_ADMIN_REVIEW
    review = closing.intake.review(complaint_id)
    (first,) = closing.orders(complaint_id)
    assert (review.id, review.kind, review.reason) == (
        result.review_id,
        ReviewKind.REOPEN,
        "It leaks again.",
    )
    assert (review.work_order_id, review.completion_submission_id is None) == (first.id, False)
    assert closing.question(complaint_id).status is InformationRequestStatus.ANSWERED
    assert closing.intake.row(complaint_id).reopen_count == 1

    closing.play()
    assert closing.runs(complaint_id) == [
        (1, WorkflowRunKind.INITIAL, WorkflowExecutionStatus.COMPLETED),
        (2, WorkflowRunKind.REOPEN, WorkflowExecutionStatus.WAITING_FOR_HUMAN),
    ]
    closing.second_pass(complaint_id)
    closing.confirm(complaint_id)
    closing.play()

    assert closing.complaint_status(complaint_id) is C.COMPLETED
    assert [order.status for order in closing.orders(complaint_id)] == [W.COMPLETED] * 2
    assert closing.runs(complaint_id)[1][2] == WorkflowExecutionStatus.COMPLETED
    assert closing.still_open(complaint_id) == []


def test_the_reopen_review_shows_the_earlier_work(closing: Closing) -> None:
    complaint_id = closing.finished()
    closing.confirm(complaint_id, STILL_BROKEN, comment="It leaks again.")

    details = GetReview(closing.uow).execute(closing.admin, closing.intake.review(complaint_id).id)

    (earlier,) = details.earlier_work
    assert earlier.work_order.completed_at is not None
    assert earlier.technician_name == "Technician"
    assert earlier.report is not None
    assert details.report == earlier.report
    assert details.complaint.complaint.reopen_count == 1


def test_a_question_about_a_reopened_complaint_keeps_the_link(closing: Closing) -> None:
    complaint_id = closing.completed()
    closing.reopen(complaint_id)
    before = closing.intake.review(complaint_id)
    closing.intake.decide(RequestComplaintChanges, complaint_id, "Which room?")

    closing.intake.answer(closing.question(complaint_id).id)

    after = closing.intake.review(complaint_id)
    assert after.version == before.version + 1
    assert (after.kind, after.reason) == (ReviewKind.REOPEN, before.reason)
    assert (after.work_order_id, after.completion_submission_id) == (
        before.work_order_id,
        before.completion_submission_id,
    )


# --- The customer's answer ----------------------------------------------------------------


@pytest.mark.parametrize("outcome", [FIXED, STILL_BROKEN])
def test_the_question_itself_takes_the_same_answer(
    closing: Closing, outcome: CompletionOutcome
) -> None:
    complaint_id = closing.finished()

    result = closing.intake.answer(
        closing.question(complaint_id).id,
        answers={"outcome": outcome.value, "comment": "It leaks again."},
    )

    expected = C.COMPLETED if outcome is FIXED else C.PENDING_ADMIN_REVIEW
    assert result.complaint_status is expected
    assert closing.complaint_status(complaint_id) is expected


def test_not_fixed_needs_a_comment(closing: Closing) -> None:
    complaint_id = closing.finished()

    acts: list[Callable[[], Any]] = [
        lambda: closing.confirm(complaint_id, STILL_BROKEN, comment="  "),
        lambda: closing.intake.answer(
            closing.question(complaint_id).id, answers={"outcome": "not_fixed"}
        ),
    ]
    for act in acts:
        with pytest.raises(MissingFieldsError) as error:
            act()
        assert error.value.details == {"missing_fields": ["comment"]}
    assert closing.question(complaint_id).status is InformationRequestStatus.OPEN


@pytest.mark.parametrize("status", sorted(set(C) - {C.AWAITING_CUSTOMER_CONFIRMATION}))
def test_there_is_nothing_to_confirm_in_any_other_status(
    closing: Closing, status: ComplaintStatus
) -> None:
    complaint_id = closing.at(status)

    with pytest.raises(ComplaintStateError):
        closing.confirm(complaint_id)
    assert closing.complaint_status(complaint_id) is status


def test_the_question_whether_it_is_fixed_is_still_not_cancellable(closing: Closing) -> None:
    complaint_id = closing.finished()

    with pytest.raises(Exception, match="cannot be cancelled"):
        CancelInformationRequest(closing.uow).execute(
            closing.admin, closing.question(complaint_id).id, reason="x", idempotency_key=key()
        )


# --- No answer ----------------------------------------------------------------------------


def test_without_an_answer_it_closes_after_seven_days(closing: Closing) -> None:
    complaint_id = closing.finished()

    assert closing.time_out(complaint_id, after=timedelta(days=6, hours=23)) is False
    assert closing.time_out(complaint_id, after=timedelta(days=7, minutes=1)) is True
    assert closing.time_out(complaint_id) is False  # The second time changes nothing.

    complaint = closing.intake.row(complaint_id)
    assert (complaint.status, complaint.closed_by) == (C.COMPLETED, ClosedBy.SYSTEM_TIMEOUT)
    assert closing.question(complaint_id).status is InformationRequestStatus.EXPIRED
    last = GetComplaintTimeline(closing.uow).execute(closing.customer, complaint_id, limit=50)[-1]
    assert (last.reason, last.actor_type) == (CLOSED_WITHOUT_ANSWER, ActorType.SYSTEM)
    audit = closing.intake.audit(complaint_id)[-1]
    assert (audit.action, audit.actor_type) == ("complaint.completed", ActorType.SYSTEM)
    # An answer after that is too late, but the customer can still reopen.
    with pytest.raises(InformationRequestNotOpenError):
        closing.intake.answer(closing.question(complaint_id).id, answers={"outcome": "fixed"})
    assert closing.reopen(complaint_id).status is C.PENDING_ADMIN_REVIEW


def test_the_organization_chooses_the_days(closing: Closing) -> None:
    with closing.session_factory.begin() as session:
        organization = session.get_one(Organization, closing.world.organization_id)
        organization.settings = {"confirmation_days": 2, "reopen_window_days": 3}

    complaint_id = closing.finished()

    assert closing.time_out(complaint_id, after=timedelta(days=2, minutes=1)) is True
    closing.intake.set(complaint_id, completed_at=datetime.now(UTC) - 4 * DAY)
    with pytest.raises(ReopenWindowClosedError):
        closing.reopen(complaint_id)


def test_the_command_closes_what_is_overdue_in_every_organization(
    closing: Closing, session_factory: Factory, org_b: World, db_settings: Settings
) -> None:
    other = Closing(make_intake(session_factory, org_b))
    overdue = [(closing, closing.finished()), (other, other.finished())]
    waiting = closing.finished()
    with session_factory.begin() as session:
        for one, complaint_id in overdue:
            question = session.get_one(InformationRequest, one.question(complaint_id).id)
            question.due_at = datetime.now(UTC) - timedelta(hours=1)

    assert run(["close-unconfirmed"], settings=db_settings) == 0

    assert [one.complaint_status(complaint_id) for one, complaint_id in overdue] == [
        C.COMPLETED,
        C.COMPLETED,
    ]
    assert closing.complaint_status(waiting) is C.AWAITING_CUSTOMER_CONFIRMATION
    assert close_unconfirmed(session_factory).closed == 0


def test_one_complaint_that_fails_does_not_stop_the_others(
    closing: Closing, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken, good = closing.finished(), closing.finished()
    broken_question = closing.question(broken).id
    real = CompleteComplaintByTimeout.execute

    def sometimes(self: Any, actor: Any, request_id: UUID, **options: Any) -> bool:
        if request_id == broken_question:
            raise RuntimeError("broken")
        return real(self, actor, request_id, **options)

    monkeypatch.setattr(CompleteComplaintByTimeout, "execute", sometimes)
    monkeypatch.setattr("app.commands.closing.BATCH", 1)
    counts = close_unconfirmed(closing.session_factory, now=datetime.now(UTC) + 8 * DAY)

    assert counts.failed == 1
    assert closing.complaint_status(good) is C.COMPLETED
    assert closing.complaint_status(broken) is C.AWAITING_CUSTOMER_CONFIRMATION


# --- Reopening ----------------------------------------------------------------------------


def test_a_completed_complaint_is_reopened_inside_the_window(closing: Closing) -> None:
    complaint_id = closing.completed()
    closing.intake.set(complaint_id, completed_at=datetime.now(UTC) - timedelta(days=13, hours=23))
    assert ComplaintAction.REOPEN in closing.details(complaint_id).allowed_actions

    result = closing.reopen(complaint_id)
    closing.play()

    assert (result.status, closing.complaint_status(complaint_id)) == (
        C.PENDING_ADMIN_REVIEW,
        C.PENDING_ADMIN_REVIEW,
    )
    closing.second_pass(complaint_id)
    assert len(closing.orders(complaint_id)) == 2
    assert [number for number, _, _ in closing.runs(complaint_id)] == [1, 2]


def test_after_the_window_only_a_follow_up_is_possible(closing: Closing) -> None:
    complaint_id = closing.completed()
    closing.intake.set(complaint_id, completed_at=datetime.now(UTC) - timedelta(days=14, hours=1))

    with pytest.raises(ReopenWindowClosedError) as error:
        closing.reopen(complaint_id)

    assert (error.value.details["window_days"], error.value.details["hint"]) == (14, "follow_up")
    assert closing.complaint_status(complaint_id) is C.COMPLETED
    follow_up = closing.intake.create(follow_up_of_complaint_id=complaint_id).complaint_id
    assert closing.intake.row(follow_up).relation_kind is RelationKind.FOLLOW_UP


@pytest.mark.parametrize("status", sorted(set(C) - {C.COMPLETED, C.AWAITING_CUSTOMER_CONFIRMATION}))
def test_nothing_else_is_reopened(closing: Closing, status: ComplaintStatus) -> None:
    complaint_id = closing.at(status)

    with pytest.raises(ComplaintStateError):
        closing.reopen(complaint_id)
    assert closing.complaint_status(complaint_id) is status


def test_reopening_before_the_end_is_the_answer_not_fixed(closing: Closing) -> None:
    complaint_id = closing.finished()

    closing.reopen(complaint_id)

    assert closing.question(complaint_id).status is InformationRequestStatus.ANSWERED
    assert closing.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW


def test_a_rejected_reopen_returns_to_the_earlier_outcome(closing: Closing) -> None:
    complaint_id = closing.completed()
    before = closing.intake.row(complaint_id)
    closing.reopen(complaint_id)
    closing.play()

    closing.intake.decide(RejectComplaint, complaint_id, "The photo shows another unit.")
    closing.play()

    after = closing.intake.row(complaint_id)
    assert after.status is C.COMPLETED
    # The window does not start again.
    assert (after.completed_at, after.closed_by) == (before.completed_at, before.closed_by)
    last = GetComplaintTimeline(closing.uow).execute(closing.customer, complaint_id, limit=50)[-1]
    assert last.reason == "The photo shows another unit."
    assert closing.runs(complaint_id)[1][2] == WorkflowExecutionStatus.COMPLETED
    assert len(closing.orders(complaint_id)) == 1


def test_an_admin_who_rejects_not_fixed_has_the_last_word(closing: Closing) -> None:
    complaint_id = closing.finished()
    closing.confirm(complaint_id, STILL_BROKEN, comment="It leaks again.")

    closing.intake.decide(RejectComplaint, complaint_id, "That is the rain.")

    complaint = closing.intake.row(complaint_id)
    assert (complaint.status, complaint.closed_by) == (C.COMPLETED, ClosedBy.ADMIN)
    assert closing.details(complaint_id).allowed_actions == [ComplaintAction.REPORT_AGAIN]
    with pytest.raises(ComplaintStateError) as error:
        closing.reopen(complaint_id)
    assert error.value.details["hint"] == "follow_up"

    # The only way left must not end at the complaint that it follows up.
    follow_up = closing.intake.create(follow_up_of_complaint_id=complaint_id).complaint_id
    assert closing.intake.row(follow_up).relation_kind is RelationKind.FOLLOW_UP


def test_a_follow_up_is_still_checked_against_the_other_complaints(closing: Closing) -> None:
    complaint_id = closing.finished()
    closing.confirm(complaint_id, STILL_BROKEN, comment="It leaks again.")
    closing.intake.decide(RejectComplaint, complaint_id, "That is the rain.")
    first = closing.intake.create(follow_up_of_complaint_id=complaint_id)

    with pytest.raises(PossibleDuplicateError) as error:
        closing.intake.create(follow_up_of_complaint_id=complaint_id)

    candidates = error.value.details["candidates"]
    assert isinstance(candidates, list)
    assert [one["display_reference"] for one in candidates] == [first.reference]


# --- Cancelling ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", sorted(BEFORE_WORK))
def test_before_any_work_a_customer_cancels_at_once(
    closing: Closing, status: ComplaintStatus
) -> None:
    complaint_id = closing.at(status)
    assert ComplaintAction.CANCEL in closing.details(complaint_id).allowed_actions

    result = closing.cancel(complaint_id)
    closing.play()

    assert (result.result, result.review_id) == (CancelOutcome.CANCELLED, None)
    complaint = closing.intake.row(complaint_id)
    assert (complaint.status, complaint.cancel_reason_code, complaint.cancel_reason_text) == (
        C.CANCELLED,
        CancelReason.CUSTOMER_REQUEST,
        "We bought a new one.",
    )
    assert complaint.cancelled_by_user_id == closing.world.customer_id
    assert closing.still_open(complaint_id) == []
    assert "ComplaintCancelled" in closing.intake.events(complaint_id)
    assert closing.intake.audit(complaint_id)[-1].action == "complaint.cancelled"


@pytest.mark.parametrize("status", sorted(BEFORE_WORK | DURING_WORK))
def test_an_admin_cancels_also_during_the_work(closing: Closing, status: ComplaintStatus) -> None:
    complaint_id = closing.at(status)

    result = closing.admin_cancel(complaint_id)
    closing.play()

    assert result.status is C.CANCELLED
    assert closing.still_open(complaint_id) == []
    assert closing.intake.row(complaint_id).cancel_reason_code is CancelReason.ADMIN_DECISION
    assert closing.details(complaint_id).view.complaint.cancel_reason_text == (
        "The building is closed."
    )
    # A run that never started is not started for a cancelled complaint.
    assert {state for _, _, state in closing.runs(complaint_id)} <= {
        WorkflowExecutionStatus.CANCELLED
    }


@pytest.mark.parametrize(
    "status", sorted({C.PENDING_REPORT_REVIEW, C.AWAITING_CUSTOMER_CONFIRMATION} | FINISHED)
)
def test_nobody_cancels_finished_work(closing: Closing, status: ComplaintStatus) -> None:
    complaint_id = closing.at(status)
    original = closing.at(C.PENDING_ADMIN_REVIEW)

    acts: list[Callable[[], Any]] = [
        lambda: closing.cancel(complaint_id),
        lambda: closing.admin_cancel(complaint_id),
        lambda: closing.duplicate(complaint_id, original),
    ]
    for act in acts:
        with pytest.raises(ComplaintStateError):
            act()
    assert closing.complaint_status(complaint_id) is status


@pytest.mark.parametrize("status", sorted(DURING_WORK))
def test_during_the_work_a_customer_asks(closing: Closing, status: ComplaintStatus) -> None:
    complaint_id = closing.at(status)

    result = closing.cancel(complaint_id)

    assert (result.result, result.status) == (CancelOutcome.CANCELLATION_REQUESTED, status)
    assert closing.complaint_status(complaint_id) is status
    review = closing.review(complaint_id, ApprovalType.CANCELLATION_REQUEST)
    assert (review.id, review.reason) == (result.review_id, "We bought a new one.")
    assert review.work_order_id == closing.order(complaint_id).id
    with pytest.raises(CancellationAlreadyRequestedError):
        closing.cancel(complaint_id)

    closing.answer_cancellation(ApproveCancellation, complaint_id)
    closing.play()

    complaint = closing.intake.row(complaint_id)
    assert (complaint.status, complaint.cancel_reason_code, complaint.cancel_reason_text) == (
        C.CANCELLED,
        CancelReason.CUSTOMER_REQUEST,
        "We bought a new one.",
    )
    assert closing.still_open(complaint_id) == []


def test_after_a_release_a_customer_still_has_to_ask(closing: Closing) -> None:
    complaint_id = closing.started()
    closing.release(complaint_id)

    def asks() -> None:
        assert closing.cancel(complaint_id).result is CancelOutcome.CANCELLATION_REQUESTED
        closing.answer_cancellation(RejectCancellation, complaint_id)

    asks()  # investigation_in_progress
    closing.play()
    asks()  # pending_assignment_approval
    closing.assign(complaint_id)
    assert closing.complaint_status(complaint_id) is C.ASSIGNED
    assert ComplaintAction.ASK_TO_CANCEL in closing.details(complaint_id).allowed_actions
    asks()


def test_after_a_release_an_admin_can_agree(closing: Closing) -> None:
    complaint_id = closing.started()
    closing.cancel(complaint_id)
    closing.release(complaint_id)
    closing.play()

    closing.answer_cancellation(ApproveCancellation, complaint_id)

    assert closing.complaint_status(complaint_id) is C.CANCELLED
    assert closing.still_open(complaint_id) == []


def test_a_new_pass_can_be_cancelled_at_once_again(closing: Closing) -> None:
    """The work of the first pass is finished. Nobody has started on the second one."""
    complaint_id = closing.completed()
    closing.reopen(complaint_id)
    closing.play()

    assert closing.cancel(complaint_id).result is CancelOutcome.CANCELLED
    closing.play()

    assert [order.status for order in closing.orders(complaint_id)] == [W.COMPLETED]
    assert closing.runs(complaint_id)[1][2] == WorkflowExecutionStatus.CANCELLED


def test_the_customer_reads_why_the_work_goes_on(closing: Closing) -> None:
    complaint_id = closing.started()
    closing.cancel(complaint_id)
    details = closing.details(complaint_id)
    assert details.cancellation_request is not None
    assert details.cancellation_request.status is ApprovalStatus.PENDING
    assert ComplaintAction.ASK_TO_CANCEL not in details.allowed_actions
    assert closing.details(complaint_id, closing.technician).cancellation_request is None

    with pytest.raises(InvalidInputError):
        closing.answer_cancellation(RejectCancellation, complaint_id, "  ")
    closing.answer_cancellation(RejectCancellation, complaint_id, "The part is already paid.")

    details = closing.details(complaint_id)
    assert details.cancellation_request is not None
    assert (details.cancellation_request.status, details.cancellation_request.answer) == (
        ApprovalStatus.REJECTED,
        "The part is already paid.",
    )
    assert closing.complaint_status(complaint_id) is C.IN_PROGRESS
    assert ComplaintAction.ASK_TO_CANCEL in details.allowed_actions


def test_the_customer_reads_why_finished_work_was_not_cancelled(closing: Closing) -> None:
    complaint_id = closing.started()
    closing.cancel(complaint_id)
    closing.submit(complaint_id)

    request = closing.details(complaint_id).cancellation_request

    assert request is not None
    assert (request.status, request.answer) == (ApprovalStatus.CANCELLED, WORK_IS_FINISHED)
    with pytest.raises(ReviewNotPendingError):
        closing.answer_cancellation(ApproveCancellation, complaint_id)


@pytest.mark.parametrize("use_case", [ApproveCancellation, RejectCancellation])
def test_a_request_to_cancel_waits_while_a_report_is_under_review(
    closing: Closing, use_case: Any
) -> None:
    complaint_id = closing.started()
    closing.cancel(complaint_id)
    closing.submit(complaint_id, NOT_FIXED)

    with pytest.raises(ComplaintStateError):
        closing.answer_cancellation(use_case, complaint_id)
    assert closing.review(complaint_id, ApprovalType.CANCELLATION_REQUEST).status is (
        ApprovalStatus.PENDING
    )

    closing.release(complaint_id)
    closing.answer_cancellation(use_case, complaint_id)


def test_an_admin_who_cancels_also_closes_the_request(closing: Closing) -> None:
    complaint_id = closing.started()
    closing.cancel(complaint_id)

    closing.admin_cancel(complaint_id)

    request = closing.review(complaint_id, ApprovalType.CANCELLATION_REQUEST)
    assert (request.status, request.closed_reason) == (
        ApprovalStatus.CANCELLED,
        COMPLAINT_WAS_CANCELLED,
    )


def test_the_technician_loses_a_cancelled_job(closing: Closing) -> None:
    complaint_id = closing.started()
    order_id = closing.order(complaint_id).id
    closing.admin_cancel(complaint_id)

    with pytest.raises(NotFoundError):
        GetWorkOrder(closing.uow).execute(closing.technician, order_id)


# --- Duplicates ---------------------------------------------------------------------------


def test_a_duplicate_is_cancelled_and_linked(closing: Closing) -> None:
    original, complaint_id = closing.at(C.PENDING_ADMIN_REVIEW), closing.assigned()

    closing.duplicate(complaint_id, original)

    complaint = closing.intake.row(complaint_id)
    assert (complaint.status, complaint.cancel_reason_code) == (C.CANCELLED, CancelReason.DUPLICATE)
    assert (complaint.related_complaint_id, complaint.relation_kind) == (
        original,
        RelationKind.DUPLICATE_OF,
    )
    reference = closing.intake.row(original).reference
    assert complaint.cancel_reason_text == f"Already reported as {reference}."
    assert closing.still_open(complaint_id) == []
    assert closing.complaint_status(original) is C.PENDING_ADMIN_REVIEW


def test_the_original_must_fit(closing: Closing, org_b: World) -> None:
    complaint_id = closing.at(C.PENDING_ADMIN_REVIEW)
    cancelled = closing.at(C.CANCELLED)
    with closing.session_factory.begin() as session:
        account = CustomerAccount(
            organization_id=closing.world.organization_id,
            account_ref=f"ACC-{uuid4().hex[:6]}",
            name="Other",
        )
        session.add(account)
        session.flush()
        account_id = account.id
    elsewhere = closing.at(C.PENDING_ADMIN_REVIEW)
    closing.intake.set(elsewhere, customer_account_id=account_id, asset_id=None)

    for original in (complaint_id, cancelled, elsewhere):
        with pytest.raises(InvalidInputError):
            closing.duplicate(complaint_id, original)
    for original in (uuid4(), org_b.ids[Complaint]):
        with pytest.raises(NotFoundError):
            closing.duplicate(complaint_id, original)
    assert closing.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW


def test_two_complaints_do_not_become_duplicates_of_each_other(closing: Closing) -> None:
    for _ in range(5):
        one, two = closing.at(C.PENDING_ADMIN_REVIEW), closing.at(C.PENDING_ADMIN_REVIEW)

        results = together(
            partial(closing.duplicate, one, two), partial(closing.duplicate, two, one)
        )

        assert _names(results) == ["CancelResult", "InvalidInputError"]
        statuses = {closing.complaint_status(one), closing.complaint_status(two)}
        assert statuses == {C.CANCELLED, C.PENDING_ADMIN_REVIEW}


# --- Notes --------------------------------------------------------------------------------


@pytest.mark.parametrize("status", sorted(set(C)))
def test_notes_belong_to_an_open_complaint(closing: Closing, status: ComplaintStatus) -> None:
    complaint_id = closing.at(status)

    if status in FINISHED:
        with pytest.raises(ComplaintStateError):
            closing.add_note(complaint_id)
        return
    closing.add_note(complaint_id, "  It is worse at night. ")

    for reader in (closing.customer, closing.admin):
        (note,) = closing.details(complaint_id, reader).view.notes
        assert (note.body, note.author_name) == ("It is worse at night.", "Customer")
    audit = closing.intake.audit(complaint_id)[-1]
    assert audit.action == "complaint.note_added"
    assert "night" not in str(audit.changes)


def test_the_technician_reads_the_notes(closing: Closing) -> None:
    complaint_id = closing.assigned()
    closing.add_note(complaint_id)

    details = GetWorkOrder(closing.uow).execute(closing.technician, closing.order(complaint_id).id)

    assert [note.body for note in details.complaint.notes] == ["It hums."]


def test_wrong_notes_are_refused(closing: Closing) -> None:
    complaint_id = closing.at(C.PENDING_ADMIN_REVIEW)

    wrongs: list[Callable[[], Any]] = [
        lambda: closing.add_note(complaint_id, "   "),
        lambda: closing.add_note(complaint_id, "x" * 4001),
        lambda: closing.add_note(complaint_id, evidence_ids=[uuid4()]),
    ]
    for wrong in wrongs:
        with pytest.raises(InvalidInputError):
            wrong()
    assert closing.count(ComplaintNote) == 1  # The one of the World.


# --- Twice, and too late ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "act"),
    [
        (C.AWAITING_CUSTOMER_CONFIRMATION, "confirm"),
        (C.COMPLETED, "reopen"),
        (C.ASSIGNED, "cancel"),
        (C.IN_PROGRESS, "cancel"),
        (C.IN_PROGRESS, "admin_cancel"),
        (C.ASSIGNED, "add_note"),
    ],
)
def test_the_same_request_twice_has_one_effect(
    closing: Closing, status: ComplaintStatus, act: str
) -> None:
    complaint_id = closing.at(status)
    version = closing.intake.row(complaint_id).version
    do = getattr(closing, act)
    same = key()

    first = do(complaint_id, key=same, version=version)
    before = closing.intake.counts(), closing.count(ComplaintNote)
    second = do(complaint_id, key=same, version=version)

    assert first == second
    assert (closing.intake.counts(), closing.count(ComplaintNote)) == before
    with pytest.raises(IdempotencyKeyReusedError):
        if act == "add_note":
            closing.add_note(complaint_id, "Something else.", key=same)
        else:
            do(complaint_id, key=same, version=version + 1)


def test_a_duplicate_and_a_decision_twice_have_one_effect(closing: Closing) -> None:
    original, complaint_id = closing.at(C.PENDING_ADMIN_REVIEW), closing.at(C.PENDING_ADMIN_REVIEW)
    version, same = closing.intake.row(complaint_id).version, key()
    first = closing.duplicate(complaint_id, original, key=same, version=version)
    assert closing.duplicate(complaint_id, original, key=same, version=version) == first

    asked, same = closing.started(), key()
    closing.cancel(asked)
    decision = closing.answer_cancellation(ApproveCancellation, asked, key=same)
    before = closing.intake.counts()
    assert closing.answer_cancellation(ApproveCancellation, asked, key=same) == decision
    assert closing.intake.counts() == before


@pytest.mark.parametrize(
    ("status", "act"),
    [
        (C.AWAITING_CUSTOMER_CONFIRMATION, "confirm"),
        (C.AWAITING_CUSTOMER_CONFIRMATION, "reopen"),
        (C.COMPLETED, "reopen"),
        (C.ASSIGNED, "cancel"),
        (C.ASSIGNED, "admin_cancel"),
        (C.IN_PROGRESS, "admin_cancel"),
    ],
)
def test_an_old_version_is_refused(closing: Closing, status: ComplaintStatus, act: str) -> None:
    complaint_id = closing.at(status)

    with pytest.raises(StaleVersionError):
        getattr(closing, act)(complaint_id, version=closing.intake.row(complaint_id).version - 1)
    assert closing.complaint_status(complaint_id) is status


def test_an_old_version_can_still_ask_to_cancel(closing: Closing) -> None:
    """The technician started while the customer was writing (Doc 03 §9)."""
    complaint_id = closing.assigned()
    seen = closing.intake.row(complaint_id).version
    closing.start(complaint_id)

    result = closing.cancel(complaint_id, version=seen)

    assert result.result is CancelOutcome.CANCELLATION_REQUESTED


def test_a_late_event_starts_no_run(closing: Closing) -> None:
    complaint_id = closing.at(C.PENDING_ADMIN_REVIEW)
    start = StartWorkflowRun(closing.uow)
    closing.cancel(complaint_id)

    assert start.execute(closing.workflow, complaint_id, 1) is None
    assert start.execute(closing.workflow, complaint_id, 2) is None
    assert closing.runs(complaint_id) == []


# --- At the same time ---------------------------------------------------------------------


def test_cancel_and_start_at_the_same_time(closing: Closing) -> None:
    """Either it is cancelled and nobody starts, or the customer has asked. Never neither."""
    seen = set()
    for _ in range(6):
        complaint_id = closing.assigned()
        version = closing.intake.row(complaint_id).version
        order_version = closing.order(complaint_id).version

        cancelled, started = together(
            partial(closing.cancel, complaint_id, version=version),
            partial(closing.start, complaint_id, version=order_version),
        )

        assert isinstance(cancelled, CancelResult)
        seen.add(cancelled.result)
        if cancelled.result is CancelOutcome.CANCELLED:
            # The technician waited, and then the job was gone.
            assert isinstance(started, Exception)
            assert closing.status(complaint_id) == (C.CANCELLED, W.CANCELLED)
        else:
            assert closing.status(complaint_id) == (C.IN_PROGRESS, W.IN_PROGRESS)
            closing.answer_cancellation(ApproveCancellation, complaint_id)
    assert seen


def test_confirm_and_timeout_at_the_same_time(closing: Closing) -> None:
    for _ in range(5):
        complaint_id = closing.finished()
        version = closing.intake.row(complaint_id).version

        answered, timed_out = together(
            partial(closing.confirm, complaint_id, version=version),
            partial(closing.time_out, complaint_id),
        )

        complaint = closing.intake.row(complaint_id)
        assert complaint.status is C.COMPLETED
        if timed_out is True:
            assert isinstance(answered, StaleVersionError)
            assert complaint.closed_by is ClosedBy.SYSTEM_TIMEOUT
        else:
            assert answered.status is C.COMPLETED
            assert complaint.closed_by is ClosedBy.CUSTOMER
        assert closing.intake.events(complaint_id).count("ComplaintCompleted") == 1


def test_fixed_and_not_fixed_at_the_same_time(closing: Closing) -> None:
    """Two people of one customer account answer."""
    complaint_id = closing.finished()
    version = closing.intake.row(complaint_id).version

    results = together(
        partial(closing.confirm, complaint_id, version=version),
        partial(closing.confirm, complaint_id, STILL_BROKEN, comment="No.", version=version),
    )

    assert _names(results) == ["ResolutionResult", "StaleVersionError"]


def test_two_admins_answer_one_request(closing: Closing) -> None:
    complaint_id = closing.started()
    closing.cancel(complaint_id)

    results = together(
        partial(closing.answer_cancellation, ApproveCancellation, complaint_id),
        partial(closing.answer_cancellation, RejectCancellation, complaint_id),
    )

    assert _names(results) == ["DecisionResult", "ReviewNotPendingError"]


def test_a_customer_who_asks_twice_at_once_asks_once(closing: Closing) -> None:
    complaint_id = closing.started()

    results = together(*[partial(closing.cancel, complaint_id)] * 3)

    assert _names(results) == [
        "CancelResult",
        "CancellationAlreadyRequestedError",
        "CancellationAlreadyRequestedError",
    ]


# --- All or nothing -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "step",
    [
        "confirm",
        "not_fixed",
        "time_out",
        "reopen",
        "cancel",
        "ask",
        "admin",
        "duplicate",
        "agree",
        "refuse",
    ],
)
def test_a_failure_in_the_middle_leaves_nothing_behind(
    closing: Closing, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    starts = {
        "confirm": C.AWAITING_CUSTOMER_CONFIRMATION,
        "not_fixed": C.AWAITING_CUSTOMER_CONFIRMATION,
        "time_out": C.AWAITING_CUSTOMER_CONFIRMATION,
        "reopen": C.COMPLETED,
        "cancel": C.ASSIGNED,
    }
    complaint_id = closing.at(starts.get(step, C.IN_PROGRESS))
    original = closing.at(C.PENDING_ADMIN_REVIEW)
    if step in ("agree", "refuse"):
        closing.cancel(complaint_id)
    acts: dict[str, Callable[[], Any]] = {
        "confirm": partial(closing.confirm, complaint_id),
        "not_fixed": partial(closing.confirm, complaint_id, STILL_BROKEN, comment="No."),
        "time_out": partial(closing.time_out, complaint_id),
        "reopen": partial(closing.reopen, complaint_id),
        "cancel": partial(closing.cancel, complaint_id),
        "ask": partial(closing.cancel, complaint_id),
        "admin": partial(closing.admin_cancel, complaint_id),
        "duplicate": partial(closing.duplicate, complaint_id, original),
        "agree": partial(closing.answer_cancellation, ApproveCancellation, complaint_id),
        "refuse": partial(closing.answer_cancellation, RejectCancellation, complaint_id),
    }

    def everything() -> tuple[Any, ...]:
        complaint = closing.intake.row(complaint_id)
        return (
            closing.intake.counts(),
            complaint.version,
            complaint.status,
            closing.status(complaint_id),
            closing.question(complaint_id).status if step in starts and step != "cancel" else None,
            sorted((row.id, row.status) for row in closing.still_open(complaint_id)),
        )

    before = everything()
    saved = SqlOutbox.add

    def save_and_fail(self: SqlOutbox, **values: Any) -> UUID:
        saved(self, **values)
        self._session.flush()
        raise RuntimeError("the power went out")

    monkeypatch.setattr(SqlOutbox, "add", save_and_fail)
    with pytest.raises(RuntimeError, match="power"):
        acts[step]()

    assert everything() == before
    monkeypatch.setattr(SqlOutbox, "add", saved)
    acts[step]()  # The same request works when the power is back.
    assert everything() != before


def test_every_important_change_writes_an_audit_event(closing: Closing) -> None:
    def last(complaint_id: UUID) -> tuple[str, UUID | None]:
        event = closing.intake.audit(complaint_id)[-1]
        assert event.organization_id == closing.world.organization_id
        return event.action, event.actor_id

    customer, admin = closing.customer.user_id, closing.admin.user_id

    complaint_id = closing.finished()
    closing.confirm(complaint_id)
    assert last(complaint_id) == ("complaint.completed", customer)
    closing.reopen(complaint_id)
    assert last(complaint_id) == ("complaint.reopened", customer)

    asked = closing.started()
    closing.cancel(asked)
    assert last(asked) == ("complaint.cancellation_requested", customer)
    closing.answer_cancellation(RejectCancellation, asked)
    assert last(asked) == ("complaint.cancellation_rejected", admin)
    closing.cancel(asked)
    closing.answer_cancellation(ApproveCancellation, asked)
    assert last(asked) == ("complaint.cancelled", admin)

    for act in (closing.admin_cancel, partial(closing.duplicate, of=complaint_id)):
        other = closing.at(C.PENDING_ADMIN_REVIEW)
        act(other)
        assert last(other) == ("complaint.cancelled", admin)


# --- Who may do what ----------------------------------------------------------------------


def test_another_organization_reaches_nothing(closing: Closing, org_b: World) -> None:
    complaint_id = closing.finished()
    question_id = closing.question(complaint_id).id
    customer, admin = org_b.person(Role.CUSTOMER), org_b.person(Role.ADMIN)

    acts: list[Callable[[], Any]] = [
        lambda: closing.confirm(complaint_id, actor=customer),
        lambda: closing.reopen(complaint_id, actor=customer),
        lambda: closing.cancel(complaint_id, actor=customer),
        lambda: closing.add_note(complaint_id, actor=customer),
        lambda: closing.admin_cancel(complaint_id, actor=admin),
        lambda: closing.duplicate(complaint_id, org_b.ids[Complaint], actor=admin),
        lambda: CompleteComplaintByTimeout(closing.uow).execute(
            closing_actor(org_b.organization_id), question_id, now=datetime.now(UTC) + 8 * DAY
        ),
    ]
    for act in acts:
        with pytest.raises(NotFoundError):
            act()


def test_another_customer_account_reaches_nothing(closing: Closing) -> None:
    complaint_id = closing.finished()
    stranger = closing.world.person(
        Role.CUSTOMER, user_id=closing.world.technician_user_id, accounts={uuid4()}
    )

    for act in (closing.confirm, closing.reopen, closing.cancel, closing.add_note):
        with pytest.raises(NotFoundError):
            act(complaint_id, actor=stranger)


def test_a_customer_who_is_also_an_admin_acts_only_for_their_own_account(
    closing: Closing,
) -> None:
    """They see every complaint, but that is not enough (ADR 0006, decision 20)."""
    both = replace(
        closing.admin,
        permissions=closing.admin.permissions | closing.customer.permissions,
        account_ids=frozenset({uuid4()}),
    )
    complaint_id = closing.finished()

    for act in (closing.confirm, closing.reopen, closing.cancel, closing.add_note):
        with pytest.raises(PermissionDeniedError):
            act(complaint_id, actor=both)


def test_each_role_is_refused_what_it_must_not_do(closing: Closing) -> None:
    complaint_id = closing.finished()
    asked = closing.started()
    closing.cancel(asked)

    for actor in (closing.admin, closing.technician, closing.workflow):
        for act in (closing.confirm, closing.reopen, closing.cancel, closing.add_note):
            with pytest.raises(PermissionDeniedError):
                act(complaint_id, actor=actor)
    for actor in (closing.customer, closing.technician, closing.workflow):
        for decide in (
            partial(closing.admin_cancel, asked, actor=actor),
            partial(closing.duplicate, asked, complaint_id, actor=actor),
            partial(closing.answer_cancellation, ApproveCancellation, asked, actor=actor),
            partial(closing.answer_cancellation, RejectCancellation, asked, actor=actor),
        ):
            with pytest.raises(PermissionDeniedError):
                decide()
    for actor in (closing.admin, closing.customer, closing.technician, closing.workflow):
        with pytest.raises(PermissionDeniedError):
            CompleteComplaintByTimeout(closing.uow).execute(actor, uuid4())
    # And the one who closes by time does nothing else.
    with pytest.raises(PermissionDeniedError):
        closing.admin_cancel(asked, actor=closing_actor(closing.world.organization_id))


def test_a_question_to_a_technician_ends_with_the_complaint(closing: Closing) -> None:
    complaint_id = closing.at(C.AWAITING_COMPLETION_DETAILS)

    closing.admin_cancel(complaint_id)

    assert closing.question(complaint_id).status is InformationRequestStatus.CANCELLED
    assert ListInformationRequests(closing.uow).execute(closing.technician, limit=10) == []


# --- Over HTTP ----------------------------------------------------------------------------


def test_a_request_to_cancel_over_http(http: Http, closing: Closing) -> None:
    complaint_id = closing.started()
    closing.add_note(complaint_id)
    closing.cancel(complaint_id)
    (item,) = http(Role.ADMIN, "/reviews/pending?type=cancellation_request").json()["items"]
    decision = f"/reviews/{item['review_id']}/decision"

    refused = http(
        Role.ADMIN, decision, {"decision": "request_changes", "expected_version": 1, "comment": "?"}
    )
    assert error_code(refused) == (422, "VALIDATION_FAILED")
    answered = http(
        Role.ADMIN, decision, {"decision": "reject", "expected_version": 1, "comment": "Paid."}
    )
    assert answered.status_code == 200

    details = http(Role.CUSTOMER, f"/complaints/{complaint_id}").json()
    assert details["cancellation_request"]["answer"] == "Paid."
    assert details["notes"][0]["body"] == "It hums."


def test_is_it_fixed_over_http(http: Http, closing: Closing) -> None:
    complaint_id = closing.finished()
    question = http(Role.CUSTOMER, f"/complaints/{complaint_id}").json()["information_requests"][0]
    responses = f"/information-requests/{question['id']}/responses"

    assert error_code(http(Role.CUSTOMER, responses, {"answers": {"outcome": "not_fixed"}})) == (
        422,
        "MISSING_FIELDS",
    )
    answered = http(
        Role.CUSTOMER, responses, {"answers": {"outcome": "not_fixed", "comment": "It leaks."}}
    )
    assert (answered.status_code, answered.json()["complaint_status"]) == (
        201,
        "pending_admin_review",
    )
    review = http(Role.ADMIN, f"/reviews/{closing.intake.review(complaint_id).id}").json()
    assert (review["kind"], review["reason"]) == ("reopen", "It leaks.")
    assert review["earlier_work"][0]["technician_name"] == "Technician"
