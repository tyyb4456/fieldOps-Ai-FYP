"""Which use case makes which decision, for every review but an assignment.

The review screen and a card in the admin's chat (ADR 0012) choose from this one map, so they can
never run different code for the same decision.
"""

from collections.abc import Mapping
from types import MappingProxyType

from app.application.reviews.cancellation_decisions import (
    ApproveCancellation,
    RejectCancellation,
)
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.decisions import OrdinaryDecision
from app.application.reviews.report_decisions import AcceptReport, RequestReportChanges
from app.domain.approvals.enums import ApprovalType, DecisionOutcome

ORDINARY_DECISIONS: Mapping[tuple[ApprovalType, DecisionOutcome], type[OrdinaryDecision]] = (
    MappingProxyType(
        {
            (ApprovalType.COMPLAINT_REVIEW, DecisionOutcome.APPROVED): ApproveComplaint,
            (ApprovalType.COMPLAINT_REVIEW, DecisionOutcome.REJECTED): RejectComplaint,
            (
                ApprovalType.COMPLAINT_REVIEW,
                DecisionOutcome.CHANGES_REQUESTED,
            ): RequestComplaintChanges,
            (ApprovalType.REPORT_REVIEW, DecisionOutcome.APPROVED): AcceptReport,
            (ApprovalType.REPORT_REVIEW, DecisionOutcome.CHANGES_REQUESTED): RequestReportChanges,
            (ApprovalType.CANCELLATION_REQUEST, DecisionOutcome.APPROVED): ApproveCancellation,
            (ApprovalType.CANCELLATION_REQUEST, DecisionOutcome.REJECTED): RejectCancellation,
        }
    )
)


def ordinary_decision(
    approval_type: ApprovalType, outcome: DecisionOutcome
) -> type[OrdinaryDecision] | None:
    """None when this review does not allow this decision at all."""
    return ORDINARY_DECISIONS.get((approval_type, outcome))
