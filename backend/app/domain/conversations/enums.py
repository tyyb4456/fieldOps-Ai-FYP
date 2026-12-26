"""Conversation values (Doc 03 §4.4)."""

from enum import StrEnum


class ConversationScope(StrEnum):
    GENERAL = "general"
    COMPLAINT = "complaint"
    WORK_ORDER = "work_order"
    KNOWLEDGE = "knowledge"


class ConversationPurpose(StrEnum):
    """A UX tag. It grants nothing."""

    INTAKE = "intake"
    SUPPORT = "support"
    REVIEW = "review"
    ASSIGNMENT_REVIEW = "assignment_review"
    TECHNICIAN_WORK = "technician_work"


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"


class MessageType(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    # Only the backend makes these, never a person and never a model.
    CARD = "card"


class CardType(StrEnum):
    """The cards that are saved as messages."""

    INFORMATION_REQUEST = "information_request"
    STATUS_UPDATE = "status_update"
    # What the assistant has prepared. It happens only when the person presses the button.
    CONFIRMATION = "confirmation"


class PinnedCardType(StrEnum):
    """What waits for an admin. Made when the chat is read, and never saved."""

    APPROVAL_REQUEST = "approval_request"
    ASSIGNMENT_REVIEW = "assignment_review"


class RunStatus(StrEnum):
    """One answer to one message (ADR 0009). The last four are final."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class RunOutcome(StrEnum):
    """How an answer ended. The same words as the final values of ``RunStatus``."""

    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class RunError(StrEnum):
    """Why there is no complete answer. Safe to show, and nothing about the cause inside."""

    ANSWER_FAILED = "ANSWER_FAILED"
    ANSWER_TOO_LONG = "ANSWER_TOO_LONG"
    ANSWER_INTERRUPTED = "ANSWER_INTERRUPTED"
    # The provider of the model does not work now, or a limit is reached.
    ASSISTANT_UNAVAILABLE = "ASSISTANT_UNAVAILABLE"


class RunEventType(StrEnum):
    """Doc 09 §9 owns these names."""

    MESSAGE_STARTED = "message_started"
    TEXT_DELTA = "text_delta"
    # What the text so far is based on.
    SOURCES = "sources"
    TOOL_CALL_STARTED = "tool_call_started"
    TOOL_RESULT = "tool_result"
    CONFIRMATION_REQUIRED = "confirmation_required"
    OPERATION_CONFIRMED = "operation_confirmed"
    OPERATION_FAILED = "operation_failed"
    APPROVAL_PENDING = "approval_pending"
    WORKFLOW_STATUS = "workflow_status"
    AGENT_STATUS = "agent_status"
    MESSAGE_COMPLETED = "message_completed"
    CARD_POSTED = "card_posted"
    STREAM_ERROR = "stream_error"


class ToolStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    # The answer ended before the tool did.
    CANCELLED = "cancelled"
