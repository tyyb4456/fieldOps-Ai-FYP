"""Values in the words that the customer sees in the app (frontend/src/features/customer/words.ts).

The model gets only these. So it cannot say a technical name, and it does not guess what one means.
"""

from collections.abc import Mapping
from types import MappingProxyType

from app.domain.approvals.enums import ApprovalStatus
from app.domain.complaints.enums import ComplaintStatus, Severity
from app.domain.complaints.rules import ComplaintAction, MatchReason

_S = ComplaintStatus

STATUS: Mapping[ComplaintStatus, str] = MappingProxyType(
    {
        _S.PENDING_ADMIN_REVIEW: "Being checked: our team is looking at it.",
        _S.AWAITING_CUSTOMER_INFO: "Needs your answer: our team has a question for the customer.",
        _S.REJECTED: "Not accepted: our team will not work on this.",
        _S.APPROVED: "Accepted: our team is preparing the work.",
        _S.INVESTIGATION_IN_PROGRESS: "Being prepared: our team is preparing the work.",
        _S.PENDING_ASSIGNMENT_APPROVAL: "Finding a technician: our team is choosing one.",
        _S.ASSIGNED: "Technician assigned: a technician has the job but has not started.",
        _S.IN_PROGRESS: "In progress: a technician is working on it.",
        _S.AWAITING_COMPLETION_DETAILS: "Checking the work: the technician has sent a report, and"
        " some details are still missing.",
        _S.PENDING_REPORT_REVIEW: "Checking the work: the technician has sent a report, and our"
        " team is checking it.",
        _S.AWAITING_CUSTOMER_CONFIRMATION: "Is it fixed?: the work is done, and the customer"
        " should say whether the problem is gone.",
        _S.COMPLETED: "Completed: this is finished.",
        _S.CANCELLED: "Cancelled: nobody works on this any more.",
    }
)

# The names of the buttons on the page of the complaint.
BUTTONS: Mapping[ComplaintAction, str] = MappingProxyType(
    {
        ComplaintAction.ADD_NOTE: "Add details",
        ComplaintAction.ADD_FILES: "Add photos and files",
        ComplaintAction.CANCEL: "Cancel complaint",
        ComplaintAction.ASK_TO_CANCEL: "Ask to cancel",
        ComplaintAction.REOPEN: "Reopen",
        ComplaintAction.REPORT_AGAIN: "Report it again",
    }
)

SEVERITY: Mapping[Severity, str] = MappingProxyType(
    {
        Severity.SAFETY_RISK: "safety risk",
        Severity.NOT_WORKING: "not working",
        Severity.PARTLY_WORKING: "partly working",
        Severity.MINOR: "small problem",
    }
)

MATCH: Mapping[MatchReason, str] = MappingProxyType(
    {
        MatchReason.OPEN: "Our team is already working on this equipment.",
        MatchReason.AWAITING_CONFIRMATION: "Our team fixed something here and waits for the"
        " customer's answer.",
        MatchReason.RECENTLY_COMPLETED: "Our team finished work on this equipment a short time"
        " ago.",
    }
)

CANCELLATION: Mapping[ApprovalStatus, str] = MappingProxyType(
    {
        ApprovalStatus.PENDING: "Our team has not decided yet. The work goes on until then.",
        ApprovalStatus.APPROVED: "Our team has accepted the request.",
        ApprovalStatus.REJECTED: "Our team did not accept the request. The work goes on.",
        ApprovalStatus.CHANGES_REQUESTED: "The request was not carried out.",
        ApprovalStatus.CANCELLED: "The request was not carried out.",
        ApprovalStatus.EXPIRED: "The request was not carried out.",
    }
)
