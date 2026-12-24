"""What the assistant prepares, and the person confirms on a card (ADR 0010, 0012 and 0013)."""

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
    # Only for admins: a decision about a review, as on the review screen.
    DECIDE_REVIEW = "decide_review"
    # Only for admins: take the job away from its technician. A new assignment review follows.
    RELEASE_ASSIGNMENT = "release_assignment"
    # Only for admins: the priority, the severity, or the equipment.
    CHANGE_COMPLAINT = "change_complaint"
    # Only for technicians, each about one of their jobs. The answer to a question about their
    # report is an ``ANSWER_QUESTION`` with a job.
    REPORT_BLOCKER = "report_blocker"
    ADD_FILES = "add_files"
    SUBMIT_COMPLETION = "submit_completion"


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
    # Of a review, as the admin decided it.
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
    # The technician no longer has the job.
    RELEASED = "released"
    # The fields of the complaint that the card names.
    CHANGED = "changed"
    # Our team sees that the technician cannot go on.
    BLOCKER_REPORTED = "blocker_reported"
    # The technician has added photos or files to the job.
    FILES_ADDED = "files_added"
    REPORT_SENT = "report_sent"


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
    # The review was decided on its page or in another chat.
    DECIDED_ELSEWHERE = "decided_elsewhere"
    # The technician was released on the page of the job or in another chat.
    RELEASED_ELSEWHERE = "released_elsewhere"
    # The chosen technician cannot take the job any more.
    TECHNICIAN_NOT_ELIGIBLE = "technician_not_eligible"
    # Our team knows already that the technician cannot go on.
    ALREADY_BLOCKED = "already_blocked"
    # The report or the answer was sent on the page of the job or in another chat.
    REPORTED_ELSEWHERE = "reported_elsewhere"
    # Something was written down on the job since, and the report on the card does not have it.
    JOB_CHANGED = "job_changed"


class ActionButton(StrEnum):
    CONFIRM = "confirm"
    REFUSE = "refuse"


_TITLES: Mapping[ActionKind, str] = MappingProxyType(
    {
        ActionKind.CANCEL_COMPLAINT: "Cancel complaint {}?",
        ActionKind.REOPEN_COMPLAINT: "Open complaint {} again?",
        ActionKind.ANSWER_QUESTION: "Send your answer for complaint {}?",
        ActionKind.CREATE_COMPLAINT: "Report this problem?",
        ActionKind.RELEASE_ASSIGNMENT: "Release the technician of complaint {}?",
        ActionKind.CHANGE_COMPLAINT: "Change complaint {}?",
    }
)

# Of a card about a technician's job, with the reference of the job.
_JOB_TITLES: Mapping[ActionKind, str] = MappingProxyType(
    {
        ActionKind.REPORT_BLOCKER: "Tell our team that you cannot go on with {}?",
        ActionKind.ADD_FILES: "Add photos and files to {}?",
        ActionKind.SUBMIT_COMPLETION: "Send the report for {}?",
        ActionKind.ANSWER_QUESTION: "Send your answer about {}?",
    }
)

# By the review (its type, or ``reopen`` for a reopen review) and the decision.
_DECISION_TITLES: Mapping[tuple[str, str], str] = MappingProxyType(
    {
        ("complaint_review", "approved"): "Approve complaint {}?",
        ("complaint_review", "rejected"): "Reject complaint {}?",
        ("complaint_review", "changes_requested"): "Ask the customer about complaint {}?",
        ("reopen", "approved"): "Approve reopening complaint {}?",
        ("reopen", "rejected"): "Reject reopening complaint {}?",
        ("reopen", "changes_requested"): "Ask the customer about reopening complaint {}?",
        ("assignment_review", "approved"): "Assign a technician to complaint {}?",
        ("assignment_review", "rejected"): "Reject all technicians for complaint {}?",
        ("report_review", "approved"): "Accept the report of complaint {}?",
        ("report_review", "changes_requested"): "Send the report of complaint {} back?",
        ("cancellation_request", "approved"): "Cancel complaint {} as the customer asked?",
        ("cancellation_request", "rejected"): "Refuse to cancel complaint {}?",
    }
)


def decision_title(review: str, decision: str, reference: str) -> str:
    """``review`` is the type of the review, or ``reopen``."""
    return _DECISION_TITLES[review, decision].format(reference)


def action_title(
    kind: ActionKind,
    reference: str | None,
    content: Mapping[str, object] | None = None,
    *,
    job: str | None = None,
) -> str:
    """A new problem has no reference yet, and its title stays the same afterwards. A decision
    needs the ``content`` of its card. ``job``: the reference, only of a card about a job."""
    if job is not None:
        return _JOB_TITLES[kind].format(job)
    if kind is ActionKind.DECIDE_REVIEW:
        if content is None or reference is None:
            raise RuntimeError("a decision always has its review and its complaint")
        return decision_title(str(content["review"]), str(content["decision"]), reference)
    return _TITLES[kind].format(reference)


def state_of(
    status: ActionStatus,
    *,
    expires_at: datetime,
    possible: bool,
    now: datetime,
    why_not: EndReason = EndReason.NOT_POSSIBLE,
) -> tuple[ActionState, EndReason | None]:
    if status is ActionStatus.REPLACED:
        return ActionState.ENDED, EndReason.REPLACED
    if status is not ActionStatus.OPEN:
        return ActionState(status.value), None
    if now >= expires_at:
        return ActionState.ENDED, EndReason.EXPIRED
    if not possible:
        return ActionState.ENDED, why_not
    return ActionState.OPEN, None
