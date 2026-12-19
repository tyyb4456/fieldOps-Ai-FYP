"""Persistence of reviews and decisions (Doc 03 §4.7)."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewRecord:
    id: UUID
    approval_type: ApprovalType
    kind: ReviewKind | None
    complaint_id: UUID
    work_order_id: UUID | None
    completion_submission_id: UUID | None
    version: int
    status: ApprovalStatus
    requested_by_user_id: UUID | None
    reason: str | None
    closed_reason: str | None
    created_at: datetime
    # Only for assignment reviews (ADR 0011 decisions 10 to 12).
    recommendation_id: UUID | None = None
    attempt: int | None = None
    manual_selection: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionRecord:
    id: UUID
    outcome: DecisionOutcome
    reason: str | None
    decided_by: str
    decided_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class PendingReview:
    review: ReviewRecord
    complaint_reference: str
    complaint_status: ComplaintStatus
    severity: Severity | None
    priority: Priority
    description: str
    account_name: str


class ReviewRepository(Protocol):
    """Reviews of the whole organization. Admins' use cases read them. For a customer, only the
    answer to their own request to cancel is read, after the complaint was found for them."""

    def get(self, review_id: UUID, *, lock: bool = False) -> ReviewRecord: ...

    def next_version(self, complaint_id: UUID, approval_type: ApprovalType) -> int: ...

    def insert(self, values: Mapping[str, object]) -> ReviewRecord: ...

    def change_status(
        self, review_id: UUID, status: ApprovalStatus, *, closed_reason: str | None = None
    ) -> ReviewRecord:
        """Only ``app.application.lifecycle`` calls this, after the transition policy."""
        ...

    def link_assignment(self, review_id: UUID, assignment_id: UUID) -> None:
        """The assignment that the approval created."""
        ...

    def open_one(self, complaint_id: UUID, approval_type: ApprovalType) -> ReviewRecord | None:
        """The pending review of this type, locked. There is at most one."""
        ...

    def latest(self, complaint_id: UUID, approval_type: ApprovalType) -> ReviewRecord | None:
        """The newest one, whatever its status."""
        ...

    def for_submission(self, submission_id: UUID) -> ReviewRecord | None:
        """The review of this report. Not a later reopen review that points to it."""
        ...

    def add_decision(
        self, review_id: UUID, outcome: DecisionOutcome, *, reason: str | None
    ) -> DecisionRecord:
        """The deciding person is the actor of the unit of work."""
        ...

    def decision(self, review_id: UUID) -> DecisionRecord | None: ...

    def assignment_rejections(self, work_order_id: UUID) -> Sequence[str | None]:
        """The comments of the work order's rejected assignment reviews, oldest first, since
        its last approved one: since it was created or its technician was last released. A
        release always follows an approval, so the approval marks where the count starts."""
        ...

    def pending_for(self, complaint_id: UUID) -> Sequence[ReviewRecord]:
        """The pending reviews of one complaint, oldest first. Not locked."""
        ...

    def count_pending(self) -> Mapping[ApprovalType, int]:
        """Types without a pending review are left out."""
        ...

    def pending(
        self, types: Collection[ApprovalType], *, after_id: UUID | None, limit: int
    ) -> Sequence[PendingReview]:
        """Complaint reviews with a safety risk first, then the oldest."""
        ...
