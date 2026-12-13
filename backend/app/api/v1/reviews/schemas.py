from datetime import datetime
from enum import StrEnum
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.complaints.schemas import ComplaintInfo
from app.application.reviews.complaint_decisions import MAX_COMMENT, DecisionResult
from app.application.reviews.ports import PendingReview
from app.application.reviews.read import ReviewDetails
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity


class ReviewTypeFilter(StrEnum):
    COMPLAINT = "complaint"
    ASSIGNMENT = "assignment"
    REPORT = "report"
    CANCELLATION_REQUEST = "cancellation_request"


APPROVAL_TYPES = {
    ReviewTypeFilter.COMPLAINT: ApprovalType.COMPLAINT_REVIEW,
    ReviewTypeFilter.ASSIGNMENT: ApprovalType.ASSIGNMENT_REVIEW,
    ReviewTypeFilter.REPORT: ApprovalType.REPORT_REVIEW,
    ReviewTypeFilter.CANCELLATION_REQUEST: ApprovalType.CANCELLATION_REQUEST,
}


class Decision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_CHANGES = "request_changes"


DECISIONS = {
    DecisionOutcome.APPROVED: Decision.APPROVE,
    DecisionOutcome.REJECTED: Decision.REJECT,
    DecisionOutcome.CHANGES_REQUESTED: Decision.REQUEST_CHANGES,
}


class PendingReviewItem(BaseModel):
    review_id: UUID
    type: ApprovalType
    kind: ReviewKind | None
    version: int
    requested_at: datetime
    reason: str | None
    complaint_id: UUID
    complaint_reference: str
    complaint_status: ComplaintStatus
    severity: Severity | None
    priority: Priority
    description: str
    account_name: str

    @classmethod
    def of(cls, pending: PendingReview) -> Self:
        return cls(
            review_id=pending.review.id,
            type=pending.review.approval_type,
            kind=pending.review.kind,
            version=pending.review.version,
            requested_at=pending.review.created_at,
            reason=pending.review.reason,
            complaint_id=pending.review.complaint_id,
            complaint_reference=pending.complaint_reference,
            complaint_status=pending.complaint_status,
            severity=pending.severity,
            priority=pending.priority,
            description=pending.description,
            account_name=pending.account_name,
        )


class PendingReviewPage(BaseModel):
    items: list[PendingReviewItem]
    next_cursor: str | None


class DecisionDetails(BaseModel):
    decision_id: UUID
    decision: Decision
    comment: str | None
    decided_by: str
    recorded_at: datetime


class CustomerAnswer(BaseModel):
    question: str
    answers: dict[str, object]
    answered_by: str
    answered_at: datetime


class ReviewDetailsOut(BaseModel):
    review_id: UUID
    type: ApprovalType
    kind: ReviewKind | None
    version: int = Field(description="Send this back as `expected_version` with the decision.")
    status: ApprovalStatus
    requested_at: datetime
    reason: str | None
    closed_reason: str | None
    decision: DecisionDetails | None
    complaint: ComplaintInfo
    customer_answers: list[CustomerAnswer]

    @classmethod
    def of(cls, details: ReviewDetails) -> Self:
        review, decision = details.review, details.decision
        return cls(
            review_id=review.id,
            type=review.approval_type,
            kind=review.kind,
            version=review.version,
            status=review.status,
            requested_at=review.created_at,
            reason=review.reason,
            closed_reason=review.closed_reason,
            decision=None
            if decision is None
            else DecisionDetails(
                decision_id=decision.id,
                decision=DECISIONS[decision.outcome],
                comment=decision.reason,
                decided_by=decision.decided_by,
                recorded_at=decision.decided_at,
            ),
            complaint=ComplaintInfo.of_view(details.complaint),
            customer_answers=[
                CustomerAnswer(
                    question=answer.prompt,
                    answers=dict(answer.answers),
                    answered_by=answer.answered_by,
                    answered_at=answer.answered_at,
                )
                for answer in details.answers
            ],
        )


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    expected_version: int = Field(ge=1, description="The review's `version`.")
    comment: str | None = Field(
        default=None,
        max_length=MAX_COMMENT,
        description="Required for `reject` and `request_changes`. The customer can read it then.",
    )


class DecisionRecorded(BaseModel):
    """``scheduled`` means that an event was saved. The next step has not happened yet."""

    review_id: UUID
    decision_id: UUID
    decision: Decision
    status: Literal["recorded"] = "recorded"
    complaint_id: UUID
    complaint_status: ComplaintStatus
    workflow_resume: Literal["scheduled"] = "scheduled"
    recorded_at: datetime

    @classmethod
    def of(cls, result: DecisionResult) -> Self:
        return cls(
            review_id=result.review_id,
            decision_id=result.decision_id,
            decision=DECISIONS[result.outcome],
            complaint_id=result.complaint_id,
            complaint_status=result.complaint_status,
            recorded_at=result.recorded_at,
        )
