"""Work-order and assignment values (Doc 03 §4.6)."""

from enum import StrEnum


class WorkOrderStatus(StrEnum):
    CREATED = "created"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    AWAITING_COMPLETION_DETAILS = "awaiting_completion_details"
    PENDING_REPORT_REVIEW = "pending_report_review"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class AssignmentStatus(StrEnum):
    PROPOSED = "proposed"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    ACTIVE = "active"
    COMPLETED = "completed"


class CompletionOutcome(StrEnum):
    """What the technician reports. Only ``fixed`` can be accepted (ADR 0006)."""

    FIXED = "fixed"
    NOT_FIXED = "not_fixed"


class ValidationResult(StrEnum):
    INCOMPLETE = "incomplete"
    COMPLETE = "complete"


class WorkUpdateType(StrEnum):
    OBSERVATION = "observation"
    MEASUREMENT = "measurement"  # The only one with a value and a unit.
    WORK_PERFORMED = "work_performed"
    NOTE = "note"
    PART_USED = "part_used"  # In the technician's words. There is no parts catalog.


class BlockerReason(StrEnum):
    """Why a technician cannot go on. What exactly is wrong is in the text."""

    PART_MISSING = "part_missing"
    TOOL_MISSING = "tool_missing"
    NO_ACCESS = "no_access"
    NOT_SAFE = "not_safe"
    HELP_NEEDED = "help_needed"
    OTHER = "other"


class BlockerEnd(StrEnum):
    """How a blocker ended."""

    # The technician said that they can go on.
    BY_TECHNICIAN = "by_technician"
    # Somebody else gets the job.
    RELEASED = "released"
    # A complete report says how it went, also when it is not fixed.
    REPORTED = "reported"
    CANCELLED = "cancelled"
