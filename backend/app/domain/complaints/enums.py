"""Complaint values (Doc 03 §4.5, §4.6, §4.18)."""

from enum import StrEnum


class ComplaintStatus(StrEnum):
    PENDING_ADMIN_REVIEW = "pending_admin_review"
    AWAITING_CUSTOMER_INFO = "awaiting_customer_info"
    REJECTED = "rejected"
    APPROVED = "approved"
    INVESTIGATION_IN_PROGRESS = "investigation_in_progress"
    PENDING_ASSIGNMENT_APPROVAL = "pending_assignment_approval"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    AWAITING_COMPLETION_DETAILS = "awaiting_completion_details"
    PENDING_REPORT_REVIEW = "pending_report_review"
    AWAITING_CUSTOMER_CONFIRMATION = "awaiting_customer_confirmation"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Severity(StrEnum):
    """What the customer reports. It never sets the priority (ADR 0006)."""

    SAFETY_RISK = "safety_risk"
    NOT_WORKING = "not_working"
    PARTLY_WORKING = "partly_working"
    MINOR = "minor"


class Priority(StrEnum):
    """What an admin decides."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class ClosedBy(StrEnum):
    CUSTOMER = "customer"
    SYSTEM_TIMEOUT = "system_timeout"
    # An admin rejected the "not fixed" of a complaint that was never completed before.
    ADMIN = "admin"


class CancelReason(StrEnum):
    CUSTOMER_REQUEST = "customer_request"
    DUPLICATE = "duplicate"
    ADMIN_DECISION = "admin_decision"


class RelationKind(StrEnum):
    FOLLOW_UP = "follow_up"
    DUPLICATE_OF = "duplicate_of"
