"""Which conversations each role can open, and how they are named (Doc 01 §1.15, Doc 09 §8.1)."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from app.common.exceptions import InvalidInputError
from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
)
from app.domain.organizations.enums import Role

MAX_TITLE = 100
# How much of the last message a list shows.
PREVIEW_LENGTH = 120
# How much of the first message becomes the automatic title.
TITLE_FROM_MESSAGE = 60
NEW_CHAT = "New chat"

# ``knowledge`` is not built (ADR 0014): questions about documents are asked in the other chats.
SCOPES: Mapping[Role, frozenset[ConversationScope]] = MappingProxyType(
    {
        Role.CUSTOMER: frozenset({ConversationScope.COMPLAINT}),
        Role.TECHNICIAN: frozenset({ConversationScope.GENERAL, ConversationScope.WORK_ORDER}),
        Role.ADMIN: frozenset({ConversationScope.GENERAL, ConversationScope.COMPLAINT}),
    }
)

# The first one is used when the app names none. A general conversation has no purpose.
_PURPOSES: Mapping[tuple[Role, ConversationScope], tuple[ConversationPurpose, ...]] = (
    MappingProxyType(
        {
            (Role.CUSTOMER, ConversationScope.COMPLAINT): (ConversationPurpose.SUPPORT,),
            (Role.ADMIN, ConversationScope.COMPLAINT): (
                ConversationPurpose.REVIEW,
                ConversationPurpose.ASSIGNMENT_REVIEW,
            ),
            (Role.TECHNICIAN, ConversationScope.WORK_ORDER): (ConversationPurpose.TECHNICIAN_WORK,),
        }
    )
)


class ConversationAction(StrEnum):
    RENAME = "rename"
    SEND_MESSAGE = "send_message"


def check_purpose(
    role: Role, scope: ConversationScope, purpose: ConversationPurpose | None, *, is_intake: bool
) -> ConversationPurpose | None:
    """It is only a label and gives no access. One that does not fit is refused."""
    possible = (ConversationPurpose.INTAKE,) if is_intake else _PURPOSES.get((role, scope), ())
    if purpose is None:
        return possible[0] if possible else None
    if purpose not in possible:
        raise InvalidInputError(
            "This purpose does not fit the conversation.", details={"field": "purpose"}
        )
    return purpose


def conversation_actions(
    status: ConversationStatus, *, writable: bool
) -> tuple[ConversationAction, ...]:
    """Nothing in a conversation about a job that the technician lost: it can only be read."""
    if not writable:
        return ()
    if status is not ConversationStatus.ACTIVE:
        return (ConversationAction.RENAME,)
    return (ConversationAction.RENAME, ConversationAction.SEND_MESSAGE)


def check_title(title: str | None) -> str | None:
    """On one line. Blank text means no name of its own, so the automatic one is shown."""
    cleaned = " ".join((title or "").split()) or None
    if cleaned is not None and len(cleaned) > MAX_TITLE:
        raise InvalidInputError(
            f"This is too long. Use at most {MAX_TITLE} characters.", details={"field": "title"}
        )
    if cleaned is not None and "\x00" in cleaned:
        raise InvalidInputError(
            "This text has a character that is not allowed.", details={"field": "title"}
        )
    return cleaned


def _start_of(content: str, length: int) -> str:
    """On one line."""
    line = " ".join(content.split())
    return line if len(line) <= length else f"{line[: length - 1].rstrip()}…"


def shown_title(
    title: str | None,
    *,
    complaint_reference: str | None,
    work_order_reference: str | None,
    first_message: str | None = None,
) -> str:
    if title is not None:
        return title
    if work_order_reference is not None:
        return f"Job {work_order_reference}"
    if complaint_reference is not None:
        return f"Complaint {complaint_reference}"
    return _start_of(first_message or "", TITLE_FROM_MESSAGE) or NEW_CHAT


def preview(content: str | None) -> str | None:
    """The start of a message, on one line."""
    return None if content is None else _start_of(content, PREVIEW_LENGTH)
