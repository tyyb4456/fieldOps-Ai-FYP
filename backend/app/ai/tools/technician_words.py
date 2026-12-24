"""Values in the words that a technician sees in the app (frontend/src/features/technician/words.ts,
next-step.tsx, frontend/src/features/work-orders/words.ts and, for the cards,
frontend/src/features/conversations/words.ts)."""

from collections.abc import Mapping
from types import MappingProxyType

from app.domain.complaints.enums import Severity
from app.domain.conversations.actions import ActionEffect, ActionState, EndReason
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.work_orders.enums import CompletionOutcome, WorkOrderStatus, WorkUpdateType

_S = WorkOrderStatus

STATUS_LABEL: Mapping[WorkOrderStatus, str] = MappingProxyType(
    {
        _S.CREATED: "No technician yet",
        _S.ASSIGNED: "New",
        _S.IN_PROGRESS: "In progress",
        _S.AWAITING_COMPLETION_DETAILS: "Report incomplete",
        _S.PENDING_REPORT_REVIEW: "Report sent",
        _S.COMPLETED: "Finished",
        _S.CANCELLED: "Cancelled",
    }
)

# What the technician does next, on the page of the job.
NEXT_STEP: Mapping[WorkOrderStatus, str] = MappingProxyType(
    {
        _S.CREATED: "Nothing: nobody has this job.",
        _S.ASSIGNED: "Start the job on its page.",
        _S.IN_PROGRESS: "Do the work, write down what is seen, measured and done, and then send"
        " the report, with a card in this chat or on the page of the job.",
        _S.AWAITING_COMPLETION_DETAILS: "Answer what our team asks about the report, with a card"
        " in this chat or on the page of the job.",
        _S.PENDING_REPORT_REVIEW: "Nothing: our team checks the report.",
        _S.COMPLETED: "Nothing: this job is finished.",
        _S.CANCELLED: "Nothing: this job was cancelled.",
    }
)

UPDATE: Mapping[WorkUpdateType, str] = MappingProxyType(
    {
        WorkUpdateType.OBSERVATION: "Seen",
        WorkUpdateType.MEASUREMENT: "Measured",
        WorkUpdateType.WORK_PERFORMED: "Done",
        WorkUpdateType.NOTE: "Note",
        WorkUpdateType.PART_USED: "Part used",
    }
)

# What a complete report can still need: the keys of ``missing_fields``.
STILL_NEEDED: Mapping[str, str] = MappingProxyType(
    {
        "work_performed": "what the technician did",
        "observations": "what the technician saw or measured",
        "outcome": "whether the problem is fixed",
        "outcome_explanation": "why it is not fixed",
    }
)
NOTHING_NEEDED = "nothing more"

OUTCOME: Mapping[CompletionOutcome, str] = MappingProxyType(
    {CompletionOutcome.FIXED: "Fixed", CompletionOutcome.NOT_FIXED: "Not fixed"}
)

SEVERITY: Mapping[Severity, str] = MappingProxyType(
    {
        Severity.SAFETY_RISK: "safety risk",
        Severity.NOT_WORKING: "not working",
        Severity.PARTLY_WORKING: "partly working",
        Severity.MINOR: "small problem",
    }
)

# Only these two are for technicians.
QUESTION: Mapping[InformationRequestKind, str] = MappingProxyType(
    {
        InformationRequestKind.COMPLETION_DETAILS: "Something is missing in your report",
        InformationRequestKind.REPORT_CORRECTION: "Your report came back",
    }
)

# --- Cards (frontend/src/features/conversations/words.ts) -----------------------------------

CARD_BUTTON: Mapping[ActionEffect, str] = MappingProxyType(
    {
        ActionEffect.BLOCKER_REPORTED: "Tell our team",
        ActionEffect.FILES_ADDED: "Add photos and files",
        ActionEffect.ANSWERED: "Send answer",
        ActionEffect.REPORT_SENT: "Send report",
    }
)

CARD_WILL: Mapping[ActionEffect, str] = MappingProxyType(
    {
        ActionEffect.BLOCKER_REPORTED: "Our team sees that the technician cannot go on, and why."
        " They keep the job.",
        ActionEffect.FILES_ADDED: "The technician chooses photos and files, and our team sees them"
        " on the job.",
        ActionEffect.ANSWERED: "Our team gets the answer in a new version of the report, and"
        " checks it.",
        ActionEffect.REPORT_SENT: "Our team gets the report and checks it.",
    }
)

CARD_DID: Mapping[ActionEffect, str] = MappingProxyType(
    {
        ActionEffect.BLOCKER_REPORTED: "The technician confirmed it, and our team sees that they"
        " cannot go on.",
        ActionEffect.FILES_ADDED: "The technician added photos or files to the job.",
        ActionEffect.ANSWERED: "The technician confirmed it, and our team has the answer.",
        ActionEffect.REPORT_SENT: "The technician confirmed it, and the report was sent.",
    }
)

CARD: Mapping[ActionState, str] = MappingProxyType(
    {
        ActionState.OPEN: "Waits for the technician to press a button on the card. Nothing was"
        " sent yet.",
        ActionState.REFUSED: "The technician said no on the card. Nothing was sent.",
        ActionState.FAILED: "The technician confirmed it, but it did not work. Nothing was sent.",
    }
)

CARD_ENDED: Mapping[EndReason, str] = MappingProxyType(
    {
        EndReason.EXPIRED: "The technician did not confirm it within 24 hours. This card sent"
        " nothing.",
        EndReason.REPLACED: "A newer card took its place. This card sent nothing.",
        EndReason.NOT_POSSIBLE: "The job has changed, so it is not possible any more. This card"
        " sent nothing.",
        EndReason.ALREADY_BLOCKED: "Our team knows already that the technician cannot go on. This"
        " card sent nothing.",
        EndReason.REPORTED_ELSEWHERE: "The report or the answer was sent on the page of the job or"
        " in another chat. This card sent nothing.",
        EndReason.JOB_CHANGED: "Something was written down on the job since, and this card does not"
        " have it. This card sent nothing. A new card has everything.",
    }
)
