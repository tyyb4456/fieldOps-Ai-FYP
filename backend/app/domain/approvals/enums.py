"""Approval values (Doc 03 §4.6, §4.7)."""

from enum import StrEnum


class ApprovalType(StrEnum):
    COMPLAINT_REVIEW = "complaint_review"
    ASSIGNMENT_REVIEW = "assignment_review"
    REPORT_REVIEW = "report_review"
    CANCELLATION_REQUEST = "cancellation_request"


class ReviewKind(StrEnum):
    """Only complaint reviews have a kind (Doc 03 §4.18)."""

    INITIAL = "initial"
    REOPEN = "reopen"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class DecisionOutcome(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
