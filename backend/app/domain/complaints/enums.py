"""Complaint values. The list is fixed in Doc 03 §4.6."""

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
