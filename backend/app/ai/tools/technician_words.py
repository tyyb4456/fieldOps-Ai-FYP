"""Values in the words that a technician sees in the app (frontend/src/features/technician/words.ts,
next-step.tsx and frontend/src/features/work-orders/words.ts)."""

from collections.abc import Mapping
from types import MappingProxyType

from app.domain.complaints.enums import Severity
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
        " the report from the page of the job.",
        _S.AWAITING_COMPLETION_DETAILS: "Answer what our team asks about the report, on the page"
        " of the job.",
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
NOTHING_NEEDED = "nothing: it can be sent from the page of the job"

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
