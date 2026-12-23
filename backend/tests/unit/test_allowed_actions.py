"""What the app may offer on jobs, reviews, and questions (ADR 0007, decision 7)."""

import pytest

from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome
from app.domain.approvals.rules import allowed_decisions
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestKind, InformationRequestStatus
from app.domain.information_requests.rules import QuestionAction, question_actions
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.work_orders.rules import (
    WorkOrderAction,
    admin_actions,
    can_edit_required_skills,
    technician_actions,
)

W = WorkOrderStatus
T = ApprovalType
APPROVE, REJECT, CHANGES = DecisionOutcome
WORKING = [WorkOrderAction.ADD_UPDATE, WorkOrderAction.ADD_FILES, WorkOrderAction.SUBMIT_COMPLETION]
REPORT_BLOCKER, END_BLOCKER = WorkOrderAction.REPORT_BLOCKER, WorkOrderAction.END_BLOCKER


@pytest.mark.parametrize("status", W)
def test_work_orders(status: WorkOrderStatus) -> None:
    technician = {
        W.ASSIGNED: [WorkOrderAction.START],
        W.IN_PROGRESS: WORKING,
        W.AWAITING_COMPLETION_DETAILS: WORKING,
    }
    possible = technician.get(status, [])
    assert technician_actions(status) == [*possible, *([REPORT_BLOCKER] if possible else [])]
    # A blocker takes nothing away.
    if possible:
        assert technician_actions(status, is_blocked=True) == [*possible, END_BLOCKER]

    always = {W.ASSIGNED, W.IN_PROGRESS, W.AWAITING_COMPLETION_DETAILS}
    assert bool(admin_actions(status, not_fixed=False)) is (status in always)
    assert bool(admin_actions(status, not_fixed=True)) is (
        status in always | {W.PENDING_REPORT_REVIEW}
    )
    assert can_edit_required_skills(status) is (status is W.CREATED)


def _decisions(kind: ApprovalType, **facts: object) -> list[DecisionOutcome]:
    values = {"status": ApprovalStatus.PENDING, "complaint_status": ComplaintStatus.IN_PROGRESS}
    return allowed_decisions(kind, **(values | facts))  # type: ignore[arg-type]


def test_reviews() -> None:
    assert _decisions(T.COMPLAINT_REVIEW) == [APPROVE, REJECT, CHANGES]
    assert _decisions(T.REPORT_REVIEW, report_is_fixed=True) == [APPROVE, CHANGES]
    assert _decisions(T.REPORT_REVIEW, report_is_fixed=False) == [CHANGES]
    assert _decisions(T.ASSIGNMENT_REVIEW, has_eligible_technician=True) == [APPROVE, REJECT]
    assert _decisions(T.ASSIGNMENT_REVIEW, has_eligible_technician=False) == [REJECT]
    # After the cap the admin chooses; no rejection, and nothing until somebody is eligible.
    manual = {"manual_selection": True}
    assert _decisions(T.ASSIGNMENT_REVIEW, has_eligible_technician=True, **manual) == [APPROVE]
    assert _decisions(T.ASSIGNMENT_REVIEW, has_eligible_technician=False, **manual) == []
    assert _decisions(T.CANCELLATION_REQUEST) == [APPROVE, REJECT]
    # First the report that the technician has sent.
    waiting = ComplaintStatus.PENDING_REPORT_REVIEW
    assert _decisions(T.CANCELLATION_REQUEST, complaint_status=waiting) == []
    for status in set(ApprovalStatus) - {ApprovalStatus.PENDING}:
        for kind in T:
            assert _decisions(kind, status=status) == []


@pytest.mark.parametrize("kind", InformationRequestKind)
def test_questions(kind: InformationRequestKind) -> None:
    def actions(status: InformationRequestStatus, **who: bool) -> list[QuestionAction]:
        return question_actions(kind, status, **({"is_addressee": False, "is_admin": False} | who))

    open_ = InformationRequestStatus.OPEN
    assert actions(open_) == []
    assert actions(open_, is_addressee=True) == [QuestionAction.ANSWER]
    can_cancel = kind is not InformationRequestKind.RESOLUTION_CONFIRMATION
    assert bool(actions(open_, is_admin=True)) is can_cancel
    for status in set(InformationRequestStatus) - {open_}:
        assert actions(status, is_addressee=True, is_admin=True) == []
