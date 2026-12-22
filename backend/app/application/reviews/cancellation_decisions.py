"""An admin's answer to a customer who asked to cancel (Doc 03 §4.18, ADR 0006 decision 32).

The customer can read the comment of both answers.
"""

from typing import ClassVar

from app.application.complaints.closing import cancel_complaint
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWork
from app.application.reviews.decisions import (
    DecisionResult,
    OpenReview,
    OrdinaryDecision,
)
from app.common.exceptions import ComplaintStateError
from app.domain.approvals.enums import ApprovalType, DecisionOutcome
from app.domain.complaints.enums import CancelReason
from app.domain.lifecycle import BEFORE_WORK, DURING_WORK, Operation, Party


class _CancellationDecision(OrdinaryDecision):
    _approval_type = ApprovalType.CANCELLATION_REQUEST
    _operation = Operation.DECIDE_CANCELLATION


class ApproveCancellation(_CancellationDecision):
    """The work ends, with the customer's own reason. Not while a report is under review: the
    admin first sends that back or releases the technician."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CANCEL
    _outcome = DecisionOutcome.APPROVED
    _action = "complaint.cancelled"

    def _apply(
        self, uow: UnitOfWork, actor: ActorContext, open_: OpenReview, comment: str | None
    ) -> DecisionResult:
        recorded = self._decide(uow, open_, comment)
        moved, changes, payload = cancel_complaint(
            uow,
            actor,
            open_.complaint,
            operation=self._operation,
            party=Party.ADMIN,
            reason_code=CancelReason.CUSTOMER_REQUEST,
            reason_text=open_.review.reason,
        )
        return self._record(
            uow,
            actor,
            open_,
            moved,
            recorded,
            event_type="ComplaintCancelled",
            payload=payload,
            changes=changes,
        )


class RejectCancellation(_CancellationDecision):
    """The work goes on. The customer may ask again."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CANCEL
    _outcome = DecisionOutcome.REJECTED
    _action = "complaint.cancellation_rejected"
    _comment_required = True

    def _apply(
        self, uow: UnitOfWork, actor: ActorContext, open_: OpenReview, comment: str | None
    ) -> DecisionResult:
        recorded = self._decide(uow, open_, comment)
        if open_.complaint.status not in BEFORE_WORK | DURING_WORK:
            raise ComplaintStateError(details={"current_status": open_.complaint.status})
        return self._record(
            uow,
            actor,
            open_,
            open_.complaint,
            recorded,
            event_type="CancellationRejected",
        )
