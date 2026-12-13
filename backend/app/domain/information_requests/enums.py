"""Information-request values (Doc 03 §4.6, §4.16)."""

from enum import StrEnum


class InformationRequestKind(StrEnum):
    COMPLAINT_CLARIFICATION = "complaint_clarification"
    COMPLETION_DETAILS = "completion_details"
    REPORT_CORRECTION = "report_correction"
    RESOLUTION_CONFIRMATION = "resolution_confirmation"


class InformationRequestSource(StrEnum):
    REVIEW_CHANGES_REQUESTED = "review_changes_requested"
    COMPLETION_VALIDATION = "completion_validation"
    REPORT_REVIEW_CHANGES_REQUESTED = "report_review_changes_requested"
    REPORT_ACCEPTED = "report_accepted"


class InformationRequestStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class SubmittedVia(StrEnum):
    CHAT_TOOL = "chat_tool"
    FORM = "form"


class FieldType(StrEnum):
    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"
    CHOICE = "choice"
