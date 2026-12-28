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

    ``checking``: a PDF that waits for its virus scan. ``refused``: the scan was against it, for
    good. Its content is deleted, and the row says why. People see that both exist, and nobody
    can open them (ADR 0015).
    """

    PENDING = "pending"
    CHECKING = "checking"
    AVAILABLE = "available"
    REFUSED = "refused"
    REJECTED = "rejected"


class FileRefusal(StrEnum):
    VIRUS = "virus"
    # A virus protection on the server can take a file away before it is checked.
    FILE_MISSING = "file_missing"
    # Also one that opens without a password, but forbids changes: the scanner cannot look inside.
    ENCRYPTED = "encrypted"


# What people see in a list, once the file is used.
SHOWN = (EvidenceStatus.CHECKING, EvidenceStatus.AVAILABLE, EvidenceStatus.REFUSED)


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
