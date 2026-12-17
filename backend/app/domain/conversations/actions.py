"""What the assistant prepares, and the customer confirms on a card (ADR 0010, decision 4)."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType

# After that the card can no longer be confirmed. Nothing has to run for it.
OPEN_FOR = timedelta(hours=24)


class ActionKind(StrEnum):
    CANCEL_COMPLAINT = "cancel_complaint"
    REOPEN_COMPLAINT = "reopen_complaint"
    ANSWER_QUESTION = "answer_question"
    CREATE_COMPLAINT = "create_complaint"


class ActionStatus(StrEnum):
    """As it is saved. All but the first are final."""

    OPEN = "open"
    DONE = "done"
    REFUSED = "refused"
    # The assistant has prepared something else in the same chat.
    REPLACED = "replaced"
    FAILED = "failed"


class ActionEffect(StrEnum):
    """What a click does to the complaint, or has done."""

    CANCELLED = "cancelled"
    # Work has started, so an admin decides.
    CANCELLATION_REQUESTED = "cancellation_requested"
    REOPENED = "reopened"
    ANSWERED = "answered"
    COMPLETED = "completed"
    # The complaint did not exist before.
    CREATED = "created"


class ActionState(StrEnum):
    """As the person sees it now."""

    OPEN = "open"
    DONE = "done"
    REFUSED = "refused"
    ENDED = "ended"
    FAILED = "failed"


class EndReason(StrEnum):
    EXPIRED = "expired"
    REPLACED = "replaced"
    # Something has changed, for example because the person has used the page of the complaint.
    NOT_POSSIBLE = "not_possible"


class ActionButton(StrEnum):
    CONFIRM = "confirm"
    REFUSE = "refuse"


_TITLES: Mapping[ActionKind, str] = MappingProxyType(
    {
        ActionKind.CANCEL_COMPLAINT: "Cancel complaint {}?",
        ActionKind.REOPEN_COMPLAINT: "Open complaint {} again?",
        ActionKind.ANSWER_QUESTION: "Send your answer for complaint {}?",
        ActionKind.CREATE_COMPLAINT: "Report this problem?",
    }
)


def action_title(kind: ActionKind, reference: str | None) -> str:
    """A new problem has no reference yet, and its title stays the same afterwards."""
    return _TITLES[kind].format(reference)


def state_of(
    status: ActionStatus, *, expires_at: datetime, possible: bool, now: datetime
) -> tuple[ActionState, EndReason | None]:
    if status is ActionStatus.REPLACED:
        return ActionState.ENDED, EndReason.REPLACED
    if status is not ActionStatus.OPEN:
        return ActionState(status.value), None
    if now >= expires_at:
        return ActionState.ENDED, EndReason.EXPIRED
    if not possible:
        return ActionState.ENDED, EndReason.NOT_POSSIBLE
    return ActionState.OPEN, None
