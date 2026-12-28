"""Keeps what a model reads short."""

from app.application.complaints.ports import ComplaintRecord

# Otherwise a model reads an empty text, and makes something up.
_DELETED = "(The details of this old complaint were deleted. Nobody can read them any more.)"


def shorten(text: str, length: int) -> str:
    """Line breaks stay. The sign at the end says that something is missing."""
    text = text.strip()
    return text if len(text) <= length else f"{text[: length - 1].rstrip()}…"


def problem_of(complaint: ComplaintRecord, length: int, *, in_a_list: bool = False) -> str:
    """What the customer has reported. In a list the summary is enough."""
    if complaint.content_deleted_at is not None:
        return _DELETED
    text = (complaint.summary if in_a_list else None) or complaint.description
    return shorten(text, length)
