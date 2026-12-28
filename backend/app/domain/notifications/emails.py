"""Which notifications also go out as an email, and when one is no longer sent (ADR 0015)."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.approvals.enums import ApprovalStatus
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.notifications.enums import EmailProblem, EmailSkip, NotificationType
from app.domain.notifications.rules import ROLES
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import AssignmentStatus

_N = NotificationType
_C = ComplaintStatus

# When there was no clear answer, the same key makes the provider send nothing twice. It keeps a
# key for 24 hours, so after this time nobody tries again without an admin.
KEY_WORKS_FOR = timedelta(hours=23)
# Older news is no news. A server without a worker must not send everything days later.
TOO_OLD_AFTER = timedelta(days=3)
# Our own error classes. The others are the names of the provider.
SERVICE_UNAVAILABLE = "service_unavailable"
NO_CLEAR_ANSWER = "no_clear_answer"
WAITED_TOO_LONG = "waited_too_long"
# The provider knows the key from an earlier attempt, and the text was another one then, for
# example before an update of the app. So that attempt may have arrived.
KEY_OF_ANOTHER_TEXT = "key_of_another_text"
# It was waiting when the backup was made, or was made again after the restore (ADR 0016).
AFTER_RESTORE = "after_restore"

# Customers get an email when they have to act or when it is over, technicians when a job comes,
# goes or comes back. Admins only for a safety risk.
EMAILED: frozenset[NotificationType] = frozenset(
    {
        _N.COMPLAINT_NOT_ACCEPTED,
        _N.QUESTION_ASKED,
        _N.QUESTION_REMINDER,
        _N.WORK_FINISHED,
        _N.CONFIRMATION_REMINDER,
        _N.COMPLAINT_CLOSED,
        _N.COMPLAINT_CANCELLED,
        _N.CANCELLATION_REFUSED,
        _N.REOPENING_REFUSED,
        _N.JOB_ASSIGNED,
        _N.JOB_CANCELLED,
        _N.JOB_TAKEN_AWAY,
        _N.REPORT_RETURNED,
        _N.COMPLAINT_REPORTED,
    }
)

_QUESTIONS = frozenset(
    {_N.QUESTION_ASKED, _N.QUESTION_REMINDER, _N.WORK_FINISHED, _N.CONFIRMATION_REMINDER}
)
# What is told is only true in these statuses.
_TRUE_IN: dict[NotificationType, Collection[ComplaintStatus]] = {
    _N.COMPLAINT_NOT_ACCEPTED: (_C.REJECTED,),
    _N.COMPLAINT_CLOSED: (_C.COMPLETED,),
    _N.REOPENING_REFUSED: (_C.COMPLETED,),
    _N.COMPLAINT_CANCELLED: (_C.CANCELLED,),
    # The work went on after the refusal, and this ends with it.
    _N.CANCELLATION_REFUSED: tuple(set(_C) - {_C.CANCELLED, _C.COMPLETED}),
}
_HAS_THE_JOB = (AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE)


def wants_email(
    type_: NotificationType, *, is_reporter: bool = False, safety_risk: bool = False
) -> bool:
    """For one person who was notified. Of the contacts of a customer only the one who reported
    the problem."""
    if type_ not in EMAILED:
        return False
    if type_ is _N.COMPLAINT_REPORTED:
        return safety_risk
    return ROLES[type_] is not Role.CUSTOMER or is_reporter


@dataclass(frozen=True, slots=True, kw_only=True)
class EmailFacts:
    """How things are at the moment of sending."""

    type: NotificationType
    # They can sign in, and still have the role, for a customer also the customer account.
    has_access: bool
    wants_emails: bool
    complaint_status: ComplaintStatus
    # Of the question, assignment, or review that it is about.
    question_status: InformationRequestStatus | None = None
    due_at: datetime | None = None
    assignment_status: AssignmentStatus | None = None
    review_status: ApprovalStatus | None = None
    # Of this person for this job, whichever assignment it is.
    current_assignment: AssignmentStatus | None = None


def reason_to_skip(facts: EmailFacts, *, now: datetime) -> EmailSkip | None:
    if not facts.has_access:
        return EmailSkip.NO_ACCESS
    if not facts.wants_emails:
        return EmailSkip.SWITCHED_OFF
    has_the_job = facts.current_assignment in _HAS_THE_JOB
    if facts.type in (_N.JOB_ASSIGNED, _N.REPORT_RETURNED) and not has_the_job:
        return EmailSkip.NO_ACCESS
    return None if _is_still_true(facts, has_the_job, now) else EmailSkip.OUTDATED


def _is_still_true(facts: EmailFacts, has_the_job: bool, now: datetime) -> bool:
    type_ = facts.type
    if type_ in _QUESTIONS or type_ is _N.REPORT_RETURNED:
        # After its time, a question "Is it fixed?" closes at any moment.
        in_time = facts.due_at is None or facts.due_at > now
        return facts.question_status is InformationRequestStatus.OPEN and in_time
    if type_ is _N.JOB_ASSIGNED:
        # Who has started knows of the job.
        return facts.assignment_status is AssignmentStatus.APPROVED
    if type_ in (_N.JOB_CANCELLED, _N.JOB_TAKEN_AWAY):
        return not has_the_job
    if type_ is _N.COMPLAINT_REPORTED:
        return facts.review_status is ApprovalStatus.PENDING
    return facts.complaint_status in _TRUE_IN[type_]


def problem_of(error_class: str | None, *, may_have_arrived: bool) -> EmailProblem:
    if may_have_arrived or error_class in (NO_CLEAR_ANSWER, KEY_OF_ANOTHER_TEXT, AFTER_RESTORE):
        return EmailProblem.UNCLEAR
    if error_class == SERVICE_UNAVAILABLE:
        return EmailProblem.SERVICE_UNAVAILABLE
    if error_class == WAITED_TOO_LONG:
        return EmailProblem.TOO_OLD
    return EmailProblem.REFUSED
