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
    """``card`` arrives with its columns in Phase 5 (Doc 12 §10.1)."""

    USER = "user"
    ASSISTANT = "assistant"
