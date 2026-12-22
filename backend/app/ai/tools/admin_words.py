"""Values in the words that an admin sees in the app (frontend/src/features/admin/words.ts and
frontend/src/features/work-orders/words.ts).

The model gets these next to the codes that its tools take, so it can answer in the words of the
screens and still filter by a status.
"""

from collections.abc import Mapping
from types import MappingProxyType

from app.application.operations.queries import BlockedReason
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity
from app.domain.technicians.eligibility import Ineligibility
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.workflows.investigation import Confidence, InvestigationStatus

_S = ComplaintStatus

STATUS: Mapping[ComplaintStatus, str] = MappingProxyType(
    {
        _S.PENDING_ADMIN_REVIEW: "To check: someone has to decide whether we work on it.",
        _S.AWAITING_CUSTOMER_INFO: "Customer was asked: the customer has a question to answer.",
        _S.APPROVED: "Approved: the work is being prepared.",
        _S.INVESTIGATION_IN_PROGRESS: "Being prepared: the work is being prepared.",
        _S.PENDING_ASSIGNMENT_APPROVAL: "Needs a technician: someone has to choose a technician.",
        _S.ASSIGNED: "Assigned: the technician has the job and has not started yet.",
        _S.IN_PROGRESS: "In progress: the technician is working on it.",
        _S.AWAITING_COMPLETION_DETAILS: "Report incomplete: the technician was asked for what is"
        " missing in the report.",
        _S.PENDING_REPORT_REVIEW: "Report to check: the technician has sent the report.",
        _S.AWAITING_CUSTOMER_CONFIRMATION: "Waits for the customer: the customer was asked"
        " whether it is fixed.",
        _S.COMPLETED: "Completed: this is finished.",
        _S.REJECTED: "Rejected: we do not work on this.",
        _S.CANCELLED: "Cancelled: nobody works on this any more.",
    }
)

# Only the label, for lists and counts.
STATUS_LABEL: Mapping[ComplaintStatus, str] = MappingProxyType(
    {status: words.split(":", 1)[0] for status, words in STATUS.items()}
)

REVIEW: Mapping[ApprovalType, str] = MappingProxyType(
    {
        ApprovalType.COMPLAINT_REVIEW: "Check the complaint",
        ApprovalType.ASSIGNMENT_REVIEW: "Choose a technician",
        ApprovalType.REPORT_REVIEW: "Check the report",
        ApprovalType.CANCELLATION_REQUEST: "Request to cancel",
    }
)
# A complaint review of a complaint that the customer has reopened.
REOPEN_REVIEW = "Check it again"

PRIORITY: Mapping[Priority, str] = MappingProxyType(
    {priority: priority.value for priority in Priority}
)

SEVERITY: Mapping[Severity, str] = MappingProxyType(
    {
        Severity.SAFETY_RISK: "safety risk",
        Severity.NOT_WORKING: "not working",
        Severity.PARTLY_WORKING: "partly working",
        Severity.MINOR: "small problem",
    }
)
NO_SEVERITY = "not given"

WORK_STATUS: Mapping[WorkOrderStatus, str] = MappingProxyType(
    {
        WorkOrderStatus.CREATED: "No technician yet",
        WorkOrderStatus.ASSIGNED: "Not started",
        WorkOrderStatus.IN_PROGRESS: "In progress",
        WorkOrderStatus.AWAITING_COMPLETION_DETAILS: "Report incomplete",
        WorkOrderStatus.PENDING_REPORT_REVIEW: "Report sent",
        WorkOrderStatus.COMPLETED: "Finished",
        WorkOrderStatus.CANCELLED: "Cancelled",
    }
)

BLOCKED: Mapping[BlockedReason, str] = MappingProxyType(
    {
        BlockedReason.NOBODY_ELIGIBLE: "No technician can take the job now. The setup data"
        " (skills, regions, working hours, time off) must change.",
        BlockedReason.WORKFLOW_FAILED: "The automatic processing stopped with an error. An"
        " operator must recover it.",
        BlockedReason.WORKFLOW_STALLED: "The automatic processing is stuck and is being retried.",
        BlockedReason.WAITING_FOR_CUSTOMER: "The customer has not answered the question.",
    }
)

NOT_ELIGIBLE: Mapping[Ineligibility, str] = MappingProxyType(
    {
        Ineligibility.TECHNICIAN_INACTIVE: "does not take jobs at the moment",
        Ineligibility.ACCOUNT_NOT_ACTIVE: "cannot sign in",
        Ineligibility.MISSING_SKILL: "does not have a required skill",
        Ineligibility.EXPIRED_SKILL: "a required certificate has expired",
        Ineligibility.REGION_NOT_COVERED: "does not work in this region",
        Ineligibility.NO_WORK_HOURS: "has no working hours in the system",
        Ineligibility.OUTSIDE_WORK_HOURS: "does not work at the planned time",
        Ineligibility.ON_TIME_OFF: "has time off",
        Ineligibility.JOB_CAP_REACHED: "has enough jobs already",
        Ineligibility.EXCLUDED: "was ruled out for this job",
    }
)

INVESTIGATION: Mapping[InvestigationStatus, str] = MappingProxyType(
    {
        InvestigationStatus.PLAIN: "Facts only: no model investigated it.",
        InvestigationStatus.COMPLETED: "Investigated.",
        InvestigationStatus.UNAVAILABLE: "Not available.",
    }
)

CONFIDENCE: Mapping[Confidence, str] = MappingProxyType(
    {confidence: f"{confidence.value} confidence" for confidence in Confidence}
)
