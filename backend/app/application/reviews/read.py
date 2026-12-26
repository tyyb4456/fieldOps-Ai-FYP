"""What waits for an admin, and everything needed to decide (Doc 09 §11)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.assignments.eligibility import find_eligible_technicians, job_requirements
from app.application.complaints.ports import ComplaintView
from app.application.completion_reports.save import shareable_files
from app.application.context import ActorContext
from app.application.evidence.ports import EvidenceRecord
from app.application.information_requests.ports import AnsweredQuestion
from app.application.investigations.ports import InvestigationRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.reviews.ports import DecisionRecord, PendingReview, ReviewRecord
from app.application.work_orders.ports import SubmissionRecord, WorkOrderRecord, WorkUpdateRecord
from app.common.exceptions import NotFoundError
from app.domain.approvals.enums import (
    ApprovalStatus,
    ApprovalType,
    DecisionOutcome,
    ReviewKind,
)
from app.domain.approvals.rules import allowed_decisions
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.technicians.eligibility import EligibilityResult
from app.domain.technicians.ranking import RankedTechnician, rank_technicians
from app.domain.work_orders.enums import AssignmentStatus, CompletionOutcome

# Who decides a review may also see it.
REVIEW_PERMISSIONS = {
    ApprovalType.COMPLAINT_REVIEW: Permission.COMPLAINT_APPROVE,
    ApprovalType.ASSIGNMENT_REVIEW: Permission.ASSIGNMENT_APPROVE,
    ApprovalType.REPORT_REVIEW: Permission.REPORT_REVIEW,
    ApprovalType.CANCELLATION_REQUEST: Permission.COMPLAINT_CANCEL,
}


def visible_types(actor: ActorContext) -> set[ApprovalType]:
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
        types = visible_types(actor)
        if approval_type is not None:
            types &= {approval_type}
        with self._open_unit_of_work(actor) as uow:
            return uow.reviews.pending(types, after_id=after_id, limit=limit)


class GetReviewType:
    """Which answers a review allows."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, review_id: UUID) -> ApprovalType:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.reviews.get(review_id).approval_type


@dataclass(frozen=True, slots=True, kw_only=True)
class EarlierWork:
    """Finished work that did not last."""

    work_order: WorkOrderRecord
    technician_name: str | None
    report: SubmissionRecord | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewDetails:
    review: ReviewRecord
    complaint: ComplaintView
    decision: DecisionRecord | None
    # What the customer answered to earlier questions, oldest first.
    answers: Sequence[AnsweredQuestion]
    allowed_decisions: Sequence[DecisionOutcome]
    work_order: WorkOrderRecord | None = None
    # Only while an assignment review is pending: who can do the job now, and who cannot.
    technicians: EligibilityResult | None = None
    # The eligible ones in the order of the ranking, calculated now with the rules of the
    # saved recommendation, so "Check again" stays right (ADR 0011 decision 9).
    ranking: Sequence[RankedTechnician] = ()
    # The work order's investigation, for an assignment review.
    investigation: InvestigationRecord | None = None
    # The report under review. For a reopen review, the last report before it.
    report: SubmissionRecord | None = None
    work_updates: Sequence[WorkUpdateRecord] = ()
    # Only while a report can be accepted: the files that the customer can get with it.
    shareable_files: Sequence[EvidenceRecord] = ()
    # Only for a reopen review, oldest first.
    earlier_work: Sequence[EarlierWork] = ()


class GetReview:
    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, review_id: UUID) -> ReviewDetails:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            review = uow.reviews.get(review_id)
            if review.approval_type not in visible_types(actor):
                raise NotFoundError()
            work_order = (
                None if review.work_order_id is None else uow.work.get(review.work_order_id)
            )
            technicians = None
            ranking: tuple[RankedTechnician, ...] = ()
            investigation = None
            if review.approval_type is ApprovalType.ASSIGNMENT_REVIEW and work_order is not None:
                investigation = uow.artifacts.investigation_for(work_order.id)
                if review.status is ApprovalStatus.PENDING:
                    now = datetime.now(UTC)
                    technicians = find_eligible_technicians(
                        uow,
                        job_requirements(uow, uow.lifecycle.get(review.complaint_id), work_order),
                        now=now,
                    )
                    ranking = rank_technicians(technicians.eligible, now=now)
            complaint = uow.lifecycle.view(review.complaint_id)
            report = (
                None
                if review.completion_submission_id is None
                else uow.work.submission(review.completion_submission_id)
            )
            allowed = allowed_decisions(
                review.approval_type,
                review.status,
                complaint_status=complaint.complaint.status,
                report_is_fixed=report is not None
                and report.content.outcome is CompletionOutcome.FIXED,
                has_eligible_technician=technicians is not None and bool(technicians.eligible),
                manual_selection=review.manual_selection,
            )
            return ReviewDetails(
                review=review,
                complaint=complaint,
                allowed_decisions=allowed,
                decision=uow.reviews.decision(review.id),
                answers=uow.information_requests.answered(
                    review.complaint_id, InformationRequestKind.COMPLAINT_CLARIFICATION
                ),
                work_order=work_order,
                technicians=technicians,
                ranking=ranking,
                investigation=investigation,
                report=report,
                work_updates=()
                if review.approval_type is not ApprovalType.REPORT_REVIEW or work_order is None
                else uow.work.updates(work_order.id),
                shareable_files=shareable_files(uow, review.complaint_id, work_order.id)
                if review.approval_type is ApprovalType.REPORT_REVIEW
                and work_order is not None
                and DecisionOutcome.APPROVED in allowed
                else (),
                earlier_work=self._earlier_work(uow, review.complaint_id)
                if review.kind is ReviewKind.REOPEN
                else (),
            )

    def _earlier_work(self, uow: UnitOfWork, complaint_id: UUID) -> list[EarlierWork]:
        earlier = []
        for work_order in uow.work.completed_for(complaint_id):
            technician = next(
                (
                    assignment.technician_name
                    for assignment in uow.work.assignments(work_order.id)
                    if assignment.status is AssignmentStatus.COMPLETED
                ),
                None,
            )
            earlier.append(
                EarlierWork(
                    work_order=work_order,
                    technician_name=technician,
                    report=uow.work.latest_submission(work_order.id),
                )
            )
        return earlier
