"""An admin takes a job away from a technician (ADR 0006, decisions 4, 5, and 31 to 33)."""

from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.lifecycle import (
    move_assignment,
    move_complaint,
    move_review,
    move_work_order,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.reviews.decisions import clean_comment
from app.application.work_orders.ports import WorkOrderRecord
from app.application.work_orders.technician import check_work_order_version, end_questions
from app.common.exceptions import WorkOrderStateError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.work_orders.enums import (
    AssignmentStatus,
    BlockerEnd,
    CompletionOutcome,
    WorkOrderStatus,
)


class ReleaseAssignment:
    """The work order waits for another technician. ``started_at`` stays, because the customer
    still has to ask to cancel. A pending request to cancel stays open too."""

    required_permission: ClassVar[Permission] = Permission.ASSIGNMENT_REJECT
    _operation = "assignment.release"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        *,
        reason: str,
        expected_version: int,
        idempotency_key: str,
    ) -> WorkOrderRecord:
        """From the page of the job."""
        actor.require(self.required_permission)
        reason = clean_comment(reason, required=True) or ""
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "work_order_id": work_order_id,
                    "reason": reason,
                    "expected_version": expected_version,
                },
            )
            if stored is not None:
                return uow.work.get(work_order_id)

            released = self.release_in(
                uow, actor, work_order_id, reason=reason, expected_version=expected_version
            )
            uow.idempotency.complete(
                operation=self._operation,
                key=idempotency_key,
                resource_id=work_order_id,
                result={},
            )
            uow.commit()
            return released

    def release_in(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        work_order_id: UUID,
        *,
        reason: str,
        expected_version: int,
    ) -> WorkOrderRecord:
        """In the caller's transaction, which commits. The click on a card calls this
        (ADR 0012)."""
        actor.require(self.required_permission)
        reason = clean_comment(reason, required=True) or ""
        complaint_id = uow.work.get(work_order_id).complaint_id
        complaint = uow.lifecycle.get(complaint_id, lock=True)
        work_order = uow.work.get(work_order_id, lock=True)
        check_work_order_version(work_order, expected_version)
        assignment = uow.work.open_assignment(work_order_id)
        if assignment is None:
            raise WorkOrderStateError(details={"current_status": work_order.status})

        conditions: tuple[Condition, ...] = ()
        report = uow.reviews.open_one(complaint.id, ApprovalType.REPORT_REVIEW)
        if report is not None and report.completion_submission_id is not None:
            submission = uow.work.submission(report.completion_submission_id)
            if submission.content.outcome is CompletionOutcome.NOT_FIXED:
                conditions = (Condition.OUTCOME_NOT_FIXED,)

        released = move_work_order(
            uow,
            work_order,
            WorkOrderStatus.CREATED,
            operation=Operation.RELEASE_ASSIGNMENT,
            party=Party.ADMIN,
            conditions=conditions,
        )
        move_assignment(
            uow,
            assignment,
            AssignmentStatus.CANCELLED,
            operation=Operation.RELEASE_ASSIGNMENT,
            party=Party.ADMIN,
        )
        # No reason here: it is about a person, and customers read the history.
        moved = move_complaint(
            uow,
            complaint,
            ComplaintStatus.INVESTIGATION_IN_PROGRESS,
            operation=Operation.RELEASE_ASSIGNMENT,
            party=Party.ADMIN,
            conditions=conditions,
        )
        if report is not None:
            move_review(
                uow,
                report,
                ApprovalStatus.CANCELLED,
                operation=Operation.RELEASE_ASSIGNMENT,
                party=Party.ADMIN,
                conditions=conditions,
                closed_reason="The technician was released.",
            )
        questions = end_questions(uow, work_order_id, InformationRequestStatus.CANCELLED)
        # It was in the way of this technician. The next one may have the part or the key.
        blocker = uow.work.end_blocker(work_order_id, BlockerEnd.RELEASED)

        uow.audit.record(
            action="assignment.released",
            resource_type="work_order",
            resource_id=work_order_id,
            reason=reason,
            changes={
                "complaint_id": complaint.id,
                "assignment_id": assignment.id,
                "technician_id": assignment.technician_id,
                "cancelled_report_review": None if report is None else report.id,
                "cancelled_questions": list(questions),
                "ended_blocker": None if blocker is None else blocker.id,
                "status": {"old": complaint.status, "new": moved.status},
            },
        )
        uow.outbox.add(
            event_type="AssignmentReleased",
            aggregate_type="work_order",
            aggregate_id=work_order_id,
            payload={
                "work_order_id": str(work_order_id),
                "complaint_id": str(complaint.id),
                "assignment_id": str(assignment.id),
            },
        )
        return released
