"""What waits for an admin, and everything needed to decide (Doc 09 §11)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintView
from app.application.context import ActorContext
from app.application.information_requests.ports import AnsweredQuestion
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.reviews.ports import DecisionRecord, PendingReview, ReviewRecord
from app.common.exceptions import NotFoundError
from app.domain.approvals.enums import ApprovalType
from app.domain.information_requests.enums import InformationRequestKind

# Who decides a review may also see it.
REVIEW_PERMISSIONS = {
    ApprovalType.COMPLAINT_REVIEW: Permission.COMPLAINT_APPROVE,
    ApprovalType.ASSIGNMENT_REVIEW: Permission.ASSIGNMENT_APPROVE,
    ApprovalType.REPORT_REVIEW: Permission.REPORT_REVIEW,
    ApprovalType.CANCELLATION_REQUEST: Permission.COMPLAINT_CANCEL,
}


def _visible_types(actor: ActorContext) -> set[ApprovalType]:
    return {
        approval_type
        for approval_type, permission in REVIEW_PERMISSIONS.items()
        if permission in actor.permissions
    }


class ListPendingReviews:
    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        *,
        approval_type: ApprovalType | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[PendingReview]:
        actor.require(self.required_permission)
        types = _visible_types(actor)
        if approval_type is not None:
            types &= {approval_type}
        with self._open_unit_of_work(actor) as uow:
            return uow.reviews.pending(types, after_id=after_id, limit=limit)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewDetails:
    review: ReviewRecord
    complaint: ComplaintView
    decision: DecisionRecord | None
    # What the customer answered to earlier questions, oldest first.
    answers: Sequence[AnsweredQuestion]


class GetReview:
    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, review_id: UUID) -> ReviewDetails:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            review = uow.reviews.get(review_id)
            if review.approval_type not in _visible_types(actor):
                raise NotFoundError()
            return ReviewDetails(
                review=review,
                complaint=uow.lifecycle.view(review.complaint_id),
                decision=uow.reviews.decision(review.id),
                answers=uow.information_requests.answered(
                    review.complaint_id, InformationRequestKind.COMPLAINT_CLARIFICATION
                ),
            )
