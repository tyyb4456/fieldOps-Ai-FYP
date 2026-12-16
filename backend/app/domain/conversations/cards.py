"""Which changes a chat tells the customer about, and the title of each card (Doc 10 §7.6).

A title is saved with the card, and the list of chats shows it too. So it says what happened,
and nothing that only some readers may see.
"""

from collections.abc import Mapping
from types import MappingProxyType

from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.lifecycle import Operation

_S = ComplaintStatus
_O = Operation

# Everything else is inner work of the organization, or a question card says it already.
_STATUS_TITLES: Mapping[tuple[ComplaintStatus, Operation], str] = MappingProxyType(
    {
        (_S.APPROVED, _O.APPROVE_COMPLAINT): "We accepted your complaint.",
        (_S.REJECTED, _O.REJECT_COMPLAINT): "We did not accept your complaint.",
        (_S.ASSIGNED, _O.APPROVE_ASSIGNMENT): "A technician has the job.",
        # Otherwise the card before it would go on saying that somebody comes.
        (
            _S.INVESTIGATION_IN_PROGRESS,
            _O.RELEASE_ASSIGNMENT,
        ): "We are looking for another technician.",
        (_S.IN_PROGRESS, _O.START_WORK): "The technician has started.",
        (_S.COMPLETED, _O.CONFIRM_RESOLUTION): "The complaint is completed.",
        (_S.COMPLETED, _O.COMPLETE_COMPLAINT_BY_TIMEOUT): "We closed the complaint.",
        # Only after the customer said that it is not fixed, or opened it again.
        (_S.COMPLETED, _O.REJECT_COMPLAINT): "We did not open the complaint again.",
        (_S.PENDING_ADMIN_REVIEW, _O.REOPEN_COMPLAINT): "The complaint is open again.",
        (_S.CANCELLED, _O.CANCEL_COMPLAINT): "The complaint is cancelled.",
        (_S.CANCELLED, _O.MARK_COMPLAINT_DUPLICATE): "The complaint is cancelled.",
        (_S.CANCELLED, _O.DECIDE_CANCELLATION): "The complaint is cancelled.",
    }
)

CANCELLATION_TITLE = "Request to cancel"

QUESTION_TITLES: Mapping[InformationRequestKind, str] = MappingProxyType(
    {
        InformationRequestKind.COMPLAINT_CLARIFICATION: "We have a question",
        InformationRequestKind.RESOLUTION_CONFIRMATION: "Is it fixed?",
        InformationRequestKind.COMPLETION_DETAILS: "Something is missing in your report",
        InformationRequestKind.REPORT_CORRECTION: "Your report came back",
    }
)


def status_title(status: ComplaintStatus, operation: Operation) -> str | None:
    """None: no card for this change."""
    return _STATUS_TITLES.get((status, operation))
