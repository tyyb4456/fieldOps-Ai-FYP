"""What belongs to the end of a complaint, and to opening it again (Doc 03 §4.18).

The use cases lock the complaint, check who acts, call one of these, and commit. So each end
has the same effects, whichever way a person took to it.
"""

from collections.abc import Collection
from datetime import UTC, datetime
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.lifecycle import (
    move_assignment,
    move_complaint,
    move_review,
    move_work_order,
    open_review,
)
from app.application.ports import EventPayload, UnitOfWork
from app.application.reviews.ports import ReviewRecord
from app.application.workflow_runs.runs import current_run_number
from app.common.exceptions import PermissionDeniedError, StaleVersionError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, ReviewKind
from app.domain.complaints.enums import CancelReason, ClosedBy, ComplaintStatus, RelationKind
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.work_orders.enums import AssignmentStatus, BlockerEnd, WorkOrderStatus

# A customer reads both.
COMPLAINT_WAS_CANCELLED = "The complaint was cancelled."
CLOSED_WITHOUT_ANSWER = "Closed automatically, because nobody answered in time."

_OPEN_ASSIGNMENTS = (
    AssignmentStatus.PROPOSED,
    AssignmentStatus.PENDING_APPROVAL,
    AssignmentStatus.APPROVED,
    AssignmentStatus.ACTIVE,
)


def lock_own_complaint(uow: UnitOfWork, actor: ActorContext, complaint_id: UUID) -> ComplaintRecord:
    """For a customer. An admin sees every complaint, but does not act for another account."""
    complaint = uow.lifecycle.get(complaint_id, lock=True)
    if complaint.customer_account_id not in actor.account_ids:
        raise PermissionDeniedError()
    return complaint


def check_version(complaint: ComplaintRecord, expected_version: int) -> None:
    if complaint.version != expected_version:
        raise StaleVersionError(details={"current_version": complaint.version})


def complete_complaint(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    *,
    closed_by: ClosedBy,
    operation: Operation,
    party: Party,
    information_request_id: UUID,
    reason: str | None = None,
) -> ComplaintRecord:
    moved = move_complaint(
        uow,
        complaint,
        ComplaintStatus.COMPLETED,
        operation=operation,
        party=party,
        reason=reason,
        values={"completed_at": datetime.now(UTC), "closed_by": closed_by},
    )
    uow.audit.record(
        action="complaint.completed",
        resource_type="complaint",
        resource_id=complaint.id,
        changes={
            "closed_by": closed_by,
            "information_request_id": information_request_id,
            "status": {"old": complaint.status, "new": moved.status},
        },
    )
    uow.outbox.add(
        event_type="ComplaintCompleted",
        aggregate_type="complaint",
        aggregate_id=complaint.id,
        payload={
            "complaint_id": str(complaint.id),
            "closed_by": closed_by,
            "run_number": current_run_number(complaint),
        },
    )
    return moved


def reopen_complaint(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    *,
    reason: str,
    conditions: Collection[Condition] = (),
) -> tuple[ComplaintRecord, ReviewRecord]:
    """Back to an admin, as a reopen review that points to the earlier work. ``completed_at``
    and ``closed_by`` stay: if the admin says no, the earlier outcome stands."""
    moved = move_complaint(
        uow,
        complaint,
        ComplaintStatus.PENDING_ADMIN_REVIEW,
        operation=Operation.REOPEN_COMPLAINT,
        party=Party.CUSTOMER,
        conditions=conditions,
        reason=reason,
        values={
            "reopen_count": complaint.reopen_count + 1,
            "last_reopened_at": datetime.now(UTC),
        },
    )
    finished = uow.work.completed_for(complaint.id)
    work_order = finished[-1] if finished else None
    report = None if work_order is None else uow.work.latest_submission(work_order.id)
    review = open_review(
        uow,
        complaint.id,
        ApprovalType.COMPLAINT_REVIEW,
        operation=Operation.REOPEN_COMPLAINT,
        party=Party.CUSTOMER,
        kind=ReviewKind.REOPEN,
        reason=reason,
        work_order_id=None if work_order is None else work_order.id,
        completion_submission_id=None if report is None else report.id,
    )
    uow.audit.record(
        action="complaint.reopened",
        resource_type="complaint",
        resource_id=complaint.id,
        changes={
            "review_id": review.id,
            "reopen_count": moved.reopen_count,
            "earlier_work_order_id": review.work_order_id,
            "status": {"old": complaint.status, "new": moved.status},
        },
    )
    uow.outbox.add(
        event_type="ComplaintReopened",
        aggregate_type="complaint",
        aggregate_id=complaint.id,
        payload={
            "complaint_id": str(complaint.id),
            "review_id": str(review.id),
            "run_number": current_run_number(moved),
        },
    )
    return moved, review


def cancel_complaint(
    uow: UnitOfWork,
    actor: ActorContext,
    complaint: ComplaintRecord,
    *,
    operation: Operation,
    party: Party,
    reason_code: CancelReason,
    reason_text: str | None,
    conditions: Collection[Condition] = (),
    duplicate_of: UUID | None = None,
) -> tuple[ComplaintRecord, dict[str, object], EventPayload]:
    """Ends the complaint with everything that is still open on it. Nothing is deleted.

    Returns what the caller writes into the audit log and into ``ComplaintCancelled``.
    """
    values: dict[str, object] = {
        "cancelled_at": datetime.now(UTC),
        "cancelled_by_user_id": actor.user_id,
        "cancel_reason_code": reason_code,
        "cancel_reason_text": reason_text,
    }
    if duplicate_of is not None:
        values |= {
            "related_complaint_id": duplicate_of,
            "relation_kind": RelationKind.DUPLICATE_OF,
        }
    moved = move_complaint(
        uow,
        complaint,
        ComplaintStatus.CANCELLED,
        operation=operation,
        party=party,
        conditions=conditions,
        reason=reason_text,
        values=values,
    )

    reviews = []
    for approval_type in ApprovalType:
        pending = uow.reviews.open_one(complaint.id, approval_type)
        if pending is not None:
            move_review(
                uow,
                pending,
                ApprovalStatus.CANCELLED,
                operation=operation,
                party=party,
                closed_reason=COMPLAINT_WAS_CANCELLED,
            )
            reviews.append(pending.id)

    work_order = uow.work.open_for(complaint.id)
    assignment_id: UUID | None = None
    blocker = None
    if work_order is not None:
        blocker = uow.work.end_blocker(work_order.id, BlockerEnd.CANCELLED)
        move_work_order(
            uow, work_order, WorkOrderStatus.CANCELLED, operation=operation, party=party
        )
        for assignment in uow.work.assignments(work_order.id):
            if assignment.status in _OPEN_ASSIGNMENTS:
                move_assignment(
                    uow, assignment, AssignmentStatus.CANCELLED, operation=operation, party=party
                )
                assignment_id = assignment.id

    # A customer does not see questions to a technician. There are none when a customer
    # cancels, because then no work has started.
    questions = uow.information_requests.page(
        status=InformationRequestStatus.OPEN, complaint_id=complaint.id, limit=10
    )
    for question in questions:
        uow.information_requests.change_status(question.id, InformationRequestStatus.CANCELLED)

    changes: dict[str, object] = {
        "reason_code": reason_code,
        "duplicate_of": duplicate_of,
        # A follow-up that is marked as a duplicate loses its first link. It is kept here.
        "earlier_relation": complaint.related_complaint_id,
        "cancelled_work_order": None if work_order is None else work_order.id,
        "cancelled_assignment": assignment_id,
        "cancelled_reviews": reviews,
        "cancelled_questions": [question.id for question in questions],
        "ended_blocker": None if blocker is None else blocker.id,
        "status": {"old": complaint.status, "new": moved.status},
    }
    payload: EventPayload = {
        "complaint_id": str(complaint.id),
        "reason_code": reason_code,
        "work_order_id": None if work_order is None else str(work_order.id),
        "assignment_id": None if assignment_id is None else str(assignment_id),
        "run_number": current_run_number(complaint),
    }
    return moved, changes, payload
