"""Which answers a review allows now (Doc 03 §4.7)."""

from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import (
    BEFORE_WORK,
    DURING_WORK,
    REVIEW_RULES,
    Condition,
    Party,
)


def allowed_decisions(
    approval_type: ApprovalType,
    status: ApprovalStatus,
    *,
    complaint_status: ComplaintStatus,
    report_is_fixed: bool = False,
    has_eligible_technician: bool = False,
    manual_selection: bool = False,
) -> list[DecisionOutcome]:
    """What the app may offer an admin. The use cases check again."""
    if status is not ApprovalStatus.PENDING:
        return []
    if (
        approval_type is ApprovalType.CANCELLATION_REQUEST
        and complaint_status not in BEFORE_WORK | DURING_WORK
    ):
        return []  # The report under review is answered first.
    conditions = {Condition.OUTCOME_FIXED} if report_is_fixed else set[Condition]()
    targets = {
        rule.target
        for rule in REVIEW_RULES[approval_type]
        if ApprovalStatus.PENDING in rule.sources
        and Party.ADMIN in rule.parties
        and (rule.condition is None or rule.condition in conditions)
    }
    if approval_type is ApprovalType.ASSIGNMENT_REVIEW and not has_eligible_technician:
        targets.discard(ApprovalStatus.APPROVED)
    if approval_type is ApprovalType.ASSIGNMENT_REVIEW and manual_selection:
        # After the cap the admin chooses; another rejection would start the loop again.
        targets.discard(ApprovalStatus.REJECTED)
    return [outcome for outcome in DecisionOutcome if ApprovalStatus(outcome) in targets]
