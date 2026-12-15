"""Evidence values (Doc 03 §4.10). The screens say "photos and files"."""

from enum import StrEnum


class EvidenceType(StrEnum):
    PHOTO = "photo"
    # Never accepted (ADR 0008). The value stays, because the table allows it.
    VIDEO = "video"
    DOCUMENT = "document"


class EvidenceStatus(StrEnum):
    """Evidence is usable only when ``available`` (Doc 11 §9.2).

    ``pending``: the row is saved, the file perhaps not yet. ``rejected``: it is being deleted,
    because it was never finished or never used. Nobody can use it any more.
    """

    PENDING = "pending"
    AVAILABLE = "available"
    REJECTED = "rejected"


class FileUse(StrEnum):
    """What a file belongs to. A file without one is a draft: uploaded while somebody fills
    in a form, and seen by nobody until the form is sent."""

    COMPLAINT = "complaint"
    JOB = "job"
    NOTE = "note"
    ANSWER = "answer"
    NOT_FIXED = "not_fixed"
    REOPEN = "reopen"
    REPORT = "report"
