"""The only code that changes the status of a complaint, a work order, an assignment, or a review.

Each function asks the transition policy first (``app.domain.lifecycle``) and writes what
always belongs to the change. Use cases call them after they locked the complaint row.
A test checks that nothing else calls the repositories' ``change_status``.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.conversations.cards import post_cancellation_request, post_status
from app.application.notifications.notify import (
    notify_refusal,
    notify_review,
    notify_status,
    notify_technician,
)
from app.application.ports import UnitOfWork
from app.application.reviews.ports import ReviewRecord
from app.application.work_orders.ports import AssignmentRecord, WorkOrderRecord
from app.common.exceptions import (
    ComplaintStateError,
    ReviewNotPendingError,
    WorkOrderStateError,
)
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, ReviewKind
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import (
    ASSIGNMENT_RULES,
    COMPLAINT_RULES,
    REVIEW_RULES,
    WORK_ORDER_RULES,
    Condition,
    Operation,
    Party,
    check_transition,
)
from app.domain.notifications.enums import NotificationType
from app.domain.work_orders.enums import AssignmentStatus, WorkOrderStatus


def create_complaint(
    uow: UnitOfWork, values: Mapping[str, object], *, operation: Operation, party: Party
) -> ComplaintRecord:
    target = ComplaintStatus.PENDING_ADMIN_REVIEW
    check_transition(COMPLAINT_RULES, None, target, operation=operation, party=party)
    complaint = uow.lifecycle.insert({**values, "status": target})
    uow.lifecycle.add_history(complaint.id, previous=None, new=target, reason=None)
    return complaint


def move_complaint(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    target: ComplaintStatus,
    *,
    operation: Operation,
    party: Party,
    conditions: Collection[Condition] = (),
    reason: str | None = None,
    values: Mapping[str, object] | None = None,
) -> ComplaintRecord:
    """``reason`` goes into the history, which the customer can read. The chats of the
    customer get their card in the same transaction, and people are notified in it."""
    check_transition(
        COMPLAINT_RULES,
        complaint.status,
        target,
        operation=operation,
        party=party,
        conditions=conditions,
        error=ComplaintStateError,
    )
    moved = uow.lifecycle.change_status(complaint.id, target, values or {})
    history_id = uow.lifecycle.add_history(
        complaint.id, previous=complaint.status, new=target, reason=reason
    )
    post_status(uow, complaint.id, history_id, target, operation)
    notify_status(uow, complaint.id, history_id, target, operation, party)
    return moved


def create_work_order(
    uow: UnitOfWork, values: Mapping[str, object], *, operation: Operation, party: Party
) -> WorkOrderRecord:
    target = WorkOrderStatus.CREATED
    check_transition(WORK_ORDER_RULES, None, target, operation=operation, party=party)
    return uow.work.insert({**values, "status": target})


def move_work_order(
    uow: UnitOfWork,
    work_order: WorkOrderRecord,
    target: WorkOrderStatus,
    *,
    operation: Operation,
    party: Party,
    conditions: Collection[Condition] = (),
    values: Mapping[str, object] | None = None,
) -> WorkOrderRecord:
    check_transition(
        WORK_ORDER_RULES,
        work_order.status,
        target,
        operation=operation,
        party=party,
        conditions=conditions,
        error=WorkOrderStateError,
    )
    return uow.work.change_status(work_order.id, target, values or {})


def create_assignment(
    uow: UnitOfWork, values: Mapping[str, object], *, operation: Operation, party: Party
) -> AssignmentRecord:
    target = AssignmentStatus.APPROVED
    check_transition(ASSIGNMENT_RULES, None, target, operation=operation, party=party)
    assignment = uow.work.insert_assignment({**values, "status": target})
    notify_technician(uow, assignment, NotificationType.JOB_ASSIGNED)
    return assignment


def move_assignment(
    uow: UnitOfWork,
    assignment: AssignmentRecord,
    target: AssignmentStatus,
    *,
    operation: Operation,
    party: Party,
    values: Mapping[str, object] | None = None,
) -> AssignmentRecord:
    check_transition(ASSIGNMENT_RULES, assignment.status, target, operation=operation, party=party)
    moved = uow.work.change_assignment_status(assignment.id, target, values or {})
    if target is AssignmentStatus.CANCELLED:
        notify_technician(
            uow,
            moved,
            NotificationType.JOB_TAKEN_AWAY
            if operation is Operation.RELEASE_ASSIGNMENT
            else NotificationType.JOB_CANCELLED,
        )
    return moved


@dataclass(frozen=True, slots=True, kw_only=True)
class AssignmentRound:
    """What only an assignment review has (ADR 0011 decisions 10 to 12)."""

    attempt: int
    manual_selection: bool = False
    recommendation_id: UUID | None = None


def open_review(
    uow: UnitOfWork,
    complaint_id: UUID,
    approval_type: ApprovalType,
    *,
    operation: Operation,
    party: Party,
    kind: ReviewKind | None = None,
    reason: str | None = None,
    work_order_id: UUID | None = None,
    completion_submission_id: UUID | None = None,
    assignment: AssignmentRound | None = None,
) -> ReviewRecord:
    target = ApprovalStatus.PENDING
    if (approval_type is ApprovalType.ASSIGNMENT_REVIEW) != (assignment is not None):
        raise ValueError("only an assignment review has a round, and it always has one")
    check_transition(REVIEW_RULES[approval_type], None, target, operation=operation, party=party)
    review = uow.reviews.insert(
        {
            "approval_type": approval_type,
            "kind": kind,
            "complaint_id": complaint_id,
            "work_order_id": work_order_id,
            "completion_submission_id": completion_submission_id,
            "version": uow.reviews.next_version(complaint_id, approval_type),
            "status": target,
            "reason": reason,
            **(
                {}
                if assignment is None
                else {
                    "attempt": assignment.attempt,
                    "manual_selection": assignment.manual_selection,
                    "recommendation_id": assignment.recommendation_id,
                }
            ),
        }
    )
    uow.outbox.add(
        event_type="ApprovalRequested",
        aggregate_type="approval_request",
        aggregate_id=review.id,
        payload={
            "review_id": str(review.id),
            "review_type": approval_type,
            "review_kind": kind,
            "complaint_id": str(complaint_id),
            "work_order_id": None if work_order_id is None else str(work_order_id),
        },
    )
    if approval_type is ApprovalType.CANCELLATION_REQUEST:
        post_cancellation_request(uow, review)
    notify_review(uow, review, operation)
    return review


def move_review(
    uow: UnitOfWork,
    review: ReviewRecord,
    target: ApprovalStatus,
    *,
    operation: Operation,
    party: Party,
    conditions: Collection[Condition] = (),
    closed_reason: str | None = None,
) -> ReviewRecord:
    check_transition(
        REVIEW_RULES[review.approval_type],
        review.status,
        target,
        operation=operation,
        party=party,
        conditions=conditions,
        error=ReviewNotPendingError,
    )
    moved = uow.reviews.change_status(review.id, target, closed_reason=closed_reason)
    notify_refusal(uow, moved, target)
    return moved
