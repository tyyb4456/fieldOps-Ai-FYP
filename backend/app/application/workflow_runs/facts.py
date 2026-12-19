"""What the lifecycle graph reads before it decides where to go (Doc 06 §5, §6.2).

The graph keeps only IDs. Every node that routes or waits reads the business records again,
because they are the truth and may have changed while the run waited. Reading changes nothing.
"""

from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.lifecycle import FINISHED
from app.domain.work_orders.enums import ValidationResult

# More questions than this about one review never happen; a review asks once.
_QUESTIONS_PER_COMPLAINT = 200


@dataclass(frozen=True, slots=True, kw_only=True)
class Item:
    """A record that the graph follows: its ID and its status now."""

    id: UUID
    status: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Report:
    """The technician's latest report of a work order."""

    id: UUID
    complete: bool
    # The admin's review of it, if the report was complete.
    review: Item | None


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecycleFacts:
    complaint_status: ComplaintStatus
    # The newest complaint review, whatever its status.
    complaint_review: Item | None
    # The review that was asked for, and the customer's question that came from it.
    review: Item | None
    question: Item | None
    work_order: Item | None
    report: Report | None

    @property
    def over(self) -> bool:
        """Rejected, cancelled, or completed: nothing is left for the run to do."""
        return self.complaint_status in FINISHED

    @property
    def cancelled(self) -> bool:
        return self.complaint_status is ComplaintStatus.CANCELLED


class ReadLifecycleFacts:
    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        review_id: UUID | None = None,
        work_order_id: UUID | None = None,
    ) -> LifecycleFacts:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            complaint = uow.lifecycle.get(complaint_id)
            latest = uow.reviews.latest(complaint_id, ApprovalType.COMPLAINT_REVIEW)
            review = None if review_id is None else uow.reviews.get(review_id)
            question = None
            if review is not None and review.approval_type is ApprovalType.COMPLAINT_REVIEW:
                asked = [
                    request
                    for request in uow.information_requests.page(
                        status=None, complaint_id=complaint_id, limit=_QUESTIONS_PER_COMPLAINT
                    )
                    if request.approval_request_id == review.id
                    and request.kind is InformationRequestKind.COMPLAINT_CLARIFICATION
                ]
                if asked:
                    question = Item(id=asked[-1].id, status=asked[-1].status)
            work_order = None if work_order_id is None else uow.work.get(work_order_id)
            report = None
            if work_order is not None:
                submission = uow.work.latest_submission(work_order.id)
                if submission is not None:
                    reviewed = uow.reviews.for_submission(submission.id)
                    report = Report(
                        id=submission.id,
                        complete=submission.validation_result is ValidationResult.COMPLETE,
                        review=None
                        if reviewed is None
                        else Item(id=reviewed.id, status=reviewed.status),
                    )
            return LifecycleFacts(
                complaint_status=complaint.status,
                complaint_review=None
                if latest is None
                else Item(id=latest.id, status=latest.status),
                review=None if review is None else Item(id=review.id, status=review.status),
                question=question,
                work_order=None
                if work_order is None
                else Item(id=work_order.id, status=work_order.status),
                report=report,
            )
