"""Evidence values (Doc 03 §4.10)."""

from enum import StrEnum


class EvidenceType(StrEnum):
    PHOTO = "photo"
    VIDEO = "video"
    DOCUMENT = "document"


class EvidenceStatus(StrEnum):
    """Evidence is usable only when ``available`` (Doc 11 §9.2)."""

    PENDING = "pending"
    AVAILABLE = "available"
    REJECTED = "rejected"
