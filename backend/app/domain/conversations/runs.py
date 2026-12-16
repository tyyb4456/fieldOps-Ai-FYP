"""Messages and the runs that answer them (ADR 0009, decisions 10 to 16)."""

from datetime import timedelta
from enum import StrEnum

from app.common.exceptions import InvalidInputError
from app.domain.conversations.enums import RunError, RunEventType, RunStatus

MAX_MESSAGE = 4000
# For each person in an organization. Trying again counts too, because it costs the same.
MESSAGES_PER_HOUR = 60
# In one process of the API. Others wait in line.
RUNS_AT_ONCE = 8
TIME_LIMIT = timedelta(minutes=2)
# A process says this often that its runs are alive. Without it for longer, a run is lost.
HEARTBEAT_EVERY = timedelta(seconds=5)
LOST_AFTER = timedelta(seconds=30)
# After the end of a run. The messages stay.
EVENTS_KEPT = timedelta(hours=24)

ACTIVE = frozenset({RunStatus.QUEUED, RunStatus.RUNNING})
# Every run has exactly one of these, at the end.
LAST_EVENTS = frozenset({RunEventType.MESSAGE_COMPLETED, RunEventType.STREAM_ERROR})

ERROR_MESSAGES = {
    RunError.ANSWER_FAILED: "The answer could not be finished. Try again.",
    RunError.ANSWER_TOO_LONG: "The answer took too long. Try again.",
    RunError.ANSWER_INTERRUPTED: "The answer was interrupted. Try again.",
    RunError.ASSISTANT_UNAVAILABLE: "The assistant is not available right now. Try again later.",
}


class RunAction(StrEnum):
    CANCEL = "cancel"
    RETRY = "retry"


def run_actions(status: RunStatus, *, writable: bool) -> tuple[RunAction, ...]:
    """For the newest run of a conversation. Older ones have none."""
    if status in ACTIVE:
        return (RunAction.CANCEL,)
    if status is RunStatus.COMPLETED or not writable:
        return ()
    return (RunAction.RETRY,)


def check_message(text: str) -> str:
    """Line breaks stay. Only the space around the text is removed."""
    cleaned = text.strip()
    if not cleaned:
        raise InvalidInputError("Write a message first.", details={"field": "message"})
    if len(cleaned) > MAX_MESSAGE:
        raise InvalidInputError(
            f"This is too long. Use at most {MAX_MESSAGE:,} characters.",
            details={"field": "message"},
        )
    if "\x00" in cleaned:
        raise InvalidInputError(
            "This text has a character that is not allowed.", details={"field": "message"}
        )
    return cleaned
