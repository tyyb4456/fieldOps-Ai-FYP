"""Who hears of which change. Everything that is not here notifies nobody (ADR 0015)."""

from collections.abc import Mapping
from types import MappingProxyType

from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.lifecycle import Operation, Party
from app.domain.notifications.enums import NotificationType
from app.domain.organizations.enums import Role

# After that, a notification is deleted.
NOTIFICATION_DAYS = 90
# A question to a customer without an answer. For "Is it fixed?" each organization has its own
# number (``confirmation_reminder_days``).
QUESTION_REMINDER_DAYS = 3

_N = NotificationType
_S = ComplaintStatus
_O = Operation

ROLES: Mapping[NotificationType, Role] = MappingProxyType(
    {
        _N.COMPLAINT_ACCEPTED: Role.CUSTOMER,
        _N.COMPLAINT_NOT_ACCEPTED: Role.CUSTOMER,
        _N.QUESTION_ASKED: Role.CUSTOMER,
        _N.TECHNICIAN_ASSIGNED: Role.CUSTOMER,
        _N.WORK_STARTED: Role.CUSTOMER,
        _N.WORK_FINISHED: Role.CUSTOMER,
        _N.QUESTION_REMINDER: Role.CUSTOMER,
        _N.CONFIRMATION_REMINDER: Role.CUSTOMER,
        _N.COMPLAINT_CLOSED: Role.CUSTOMER,
        _N.COMPLAINT_CANCELLED: Role.CUSTOMER,
        _N.CANCELLATION_REFUSED: Role.CUSTOMER,
        _N.REOPENING_REFUSED: Role.CUSTOMER,
        _N.JOB_ASSIGNED: Role.TECHNICIAN,
        _N.JOB_CANCELLED: Role.TECHNICIAN,
        _N.JOB_TAKEN_AWAY: Role.TECHNICIAN,
        _N.REPORT_RETURNED: Role.TECHNICIAN,
        _N.REPORT_INCOMPLETE: Role.TECHNICIAN,
        _N.COMPLAINT_REPORTED: Role.ADMIN,
        _N.TECHNICIAN_NEEDED: Role.ADMIN,
        _N.REPORT_SUBMITTED: Role.ADMIN,
        _N.CANCELLATION_REQUESTED: Role.ADMIN,
        _N.COMPLAINT_REOPENED: Role.ADMIN,
        _N.JOB_BLOCKED: Role.ADMIN,
        _N.COMPLAINT_COMPLETED: Role.ADMIN,
    }
)

_STATUS: Mapping[tuple[ComplaintStatus, Operation], tuple[NotificationType, ...]] = (
    MappingProxyType(
        {
            (_S.APPROVED, _O.APPROVE_COMPLAINT): (_N.COMPLAINT_ACCEPTED,),
            (_S.REJECTED, _O.REJECT_COMPLAINT): (_N.COMPLAINT_NOT_ACCEPTED,),
            (_S.ASSIGNED, _O.APPROVE_ASSIGNMENT): (_N.TECHNICIAN_ASSIGNED,),
            # Not when a report came back: that is inner work.
            (_S.IN_PROGRESS, _O.START_WORK): (_N.WORK_STARTED,),
            (_S.COMPLETED, _O.CONFIRM_RESOLUTION): (_N.COMPLAINT_COMPLETED,),
            (_S.COMPLETED, _O.COMPLETE_COMPLAINT_BY_TIMEOUT): (
                _N.COMPLAINT_CLOSED,
                _N.COMPLAINT_COMPLETED,
            ),
            # Only after the customer said that it is not fixed, or opened it again.
            (_S.COMPLETED, _O.REJECT_COMPLAINT): (_N.REOPENING_REFUSED,),
            (_S.CANCELLED, _O.CANCEL_COMPLAINT): (_N.COMPLAINT_CANCELLED,),
            (_S.CANCELLED, _O.MARK_COMPLAINT_DUPLICATE): (_N.COMPLAINT_CANCELLED,),
            (_S.CANCELLED, _O.DECIDE_CANCELLATION): (_N.COMPLAINT_CANCELLED,),
        }
    )
)

_REVIEWS: Mapping[tuple[ApprovalType, Operation], NotificationType] = MappingProxyType(
    {
        # Not when a review comes back after a question: the complaint is not new then.
        (ApprovalType.COMPLAINT_REVIEW, _O.CREATE_COMPLAINT): _N.COMPLAINT_REPORTED,
        (ApprovalType.COMPLAINT_REVIEW, _O.REOPEN_COMPLAINT): _N.COMPLAINT_REOPENED,
        (ApprovalType.ASSIGNMENT_REVIEW, _O.PREPARE_ASSIGNMENT_REVIEW): _N.TECHNICIAN_NEEDED,
        (ApprovalType.REPORT_REVIEW, _O.SUBMIT_COMPLETION): _N.REPORT_SUBMITTED,
        (ApprovalType.CANCELLATION_REQUEST, _O.CANCEL_COMPLAINT): _N.CANCELLATION_REQUESTED,
    }
)

QUESTIONS: Mapping[InformationRequestKind, NotificationType] = MappingProxyType(
    {
        InformationRequestKind.COMPLAINT_CLARIFICATION: _N.QUESTION_ASKED,
        InformationRequestKind.RESOLUTION_CONFIRMATION: _N.WORK_FINISHED,
        InformationRequestKind.COMPLETION_DETAILS: _N.REPORT_INCOMPLETE,
        InformationRequestKind.REPORT_CORRECTION: _N.REPORT_RETURNED,
    }
)

# Only questions to customers. A technician has the job in their list until it is done.
REMINDERS: Mapping[InformationRequestKind, NotificationType] = MappingProxyType(
    {
        InformationRequestKind.COMPLAINT_CLARIFICATION: _N.QUESTION_REMINDER,
        InformationRequestKind.RESOLUTION_CONFIRMATION: _N.CONFIRMATION_REMINDER,
    }
)


def for_status(
    status: ComplaintStatus, operation: Operation, party: Party
) -> tuple[NotificationType, ...]:
    if status is ComplaintStatus.CANCELLED and party is Party.CUSTOMER:
        return ()  # Customers hear only that we have cancelled it.
    return _STATUS.get((status, operation), ())


def for_review(approval_type: ApprovalType, operation: Operation) -> NotificationType | None:
    return _REVIEWS.get((approval_type, operation))
