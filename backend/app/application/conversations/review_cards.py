"""An admin's decision about a review, on a card in their chat (ADR 0012, Part B).

The assistant only prepares it. The click runs the same use case as the review screen
(``ORDINARY_DECISIONS``), in the transaction of the card, with the same permission, state and
version checks, the same audit and the same outbox event. An assignment review has its own two
use cases (Part C): the choice of a technician, whom the rules check again now and on the click,
and "none of these".
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.conversations.reports import SavedLine
from app.application.ports import UnitOfWork
from app.application.reviews.assignment_decisions import (
    ApproveAssignment,
    RejectAssignment,
    check_technician,
)
from app.application.reviews.decisions import DecisionInput, OrdinaryDecision, ReviewDecision
from app.application.reviews.ordinary import ordinary_decision
from app.application.reviews.ports import ReviewRecord
from app.common.exceptions import (
    ComplaintStateError,
    InvalidInputError,
    ManualSelectionRequiredError,
    ReportNotFixedError,
    ReviewNotPendingError,
)
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.approvals.rules import allowed_decisions
from app.domain.conversations.actions import ActionEffect
from app.domain.technicians.eligibility import Ineligibility
from app.domain.work_orders.enums import CompletionOutcome

# A reopen review is a complaint review, but it is decided with other words.
REOPEN = "reopen"


def review_name(review: ReviewRecord) -> str:
    """How the card and the words name it: the type, or ``reopen``."""
    return REOPEN if review.kind is ReviewKind.REOPEN else review.approval_type.value


def outcome_of(content: Mapping[str, object]) -> DecisionOutcome:
    return DecisionOutcome(str(content["decision"]))


def comment_of(content: Mapping[str, object]) -> str | None:
    return cast("str | None", content.get("comment"))


_ASSIGNMENT_DECISIONS: Mapping[DecisionOutcome, type[ReviewDecision]] = {
    DecisionOutcome.APPROVED: ApproveAssignment,
    DecisionOutcome.REJECTED: RejectAssignment,
}


def decision_for(review: ReviewRecord, outcome: DecisionOutcome) -> type[ReviewDecision]:
    """The use case of the review screen. Raises when this review does not allow it at all."""
    use_case: type[ReviewDecision] | None
    if review.approval_type is ApprovalType.ASSIGNMENT_REVIEW:
        use_case = _ASSIGNMENT_DECISIONS.get(outcome)
    else:
        use_case = ordinary_decision(review.approval_type, outcome)
    if use_case is None:
        raise InvalidInputError(
            f"This review cannot be {outcome.value.replace('_', ' ')}.",
            details={"field": "decision"},
        )
    return use_case


def _review(uow: UnitOfWork, review_id: UUID | None) -> ReviewRecord:
    if review_id is None:
        raise RuntimeError("a decision always has its review")
    return uow.reviews.get(review_id)


def decision_effect(
    uow: UnitOfWork, actor: ActorContext, action: NewAction, complaint: ComplaintRecord
) -> ActionEffect:
    """What a click does now. Raises when it is not possible, as the use case would."""
    review = _review(uow, action.approval_request_id)
    if review.complaint_id != complaint.id:
        raise RuntimeError("a decision is always about the review of its complaint")
    outcome = outcome_of(action.content)
    actor.require(decision_for(review, outcome).required_permission)
    if review.status is not ApprovalStatus.PENDING:
        raise ReviewNotPendingError()
    if review.approval_type is ApprovalType.ASSIGNMENT_REVIEW:
        _check_assignment(uow, review, complaint, outcome, action.technician_id)
        return ActionEffect(outcome.value)
    report_is_fixed = False
    if review.completion_submission_id is not None:
        report = uow.work.submission(review.completion_submission_id)
        report_is_fixed = report.content.outcome is CompletionOutcome.FIXED
    allowed = allowed_decisions(
        review.approval_type,
        review.status,
        complaint_status=complaint.status,
        report_is_fixed=report_is_fixed,
    )
    if outcome not in allowed:
        if review.approval_type is ApprovalType.REPORT_REVIEW and not report_is_fixed:
            raise ReportNotFixedError()
        raise ComplaintStateError(details={"current_status": complaint.status})
    return ActionEffect(outcome.value)


def _check_assignment(
    uow: UnitOfWork,
    review: ReviewRecord,
    complaint: ComplaintRecord,
    outcome: DecisionOutcome,
    technician_id: UUID | None,
) -> None:
    """The rules of the review screen, now. Nobody is locked: the use case does that."""
    if outcome is DecisionOutcome.REJECTED:
        if review.manual_selection:
            raise ManualSelectionRequiredError()
        return
    if technician_id is None or review.work_order_id is None:
        raise RuntimeError("an assignment always has a technician and a job")
    order = uow.work.get(review.work_order_id)
    check_technician(uow, complaint, order, technician_id, now=datetime.now(UTC))


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianOnCard:
    id: UUID
    name: str


def technician_on_card(uow: UnitOfWork, technician_id: UUID) -> TechnicianOnCard:
    """Their name now, also of somebody who takes no jobs any more."""
    (facts,) = uow.technicians.facts(now=datetime.now(UTC), technician_ids=[technician_id])
    return TechnicianOnCard(id=facts.technician_id, name=facts.name)


@dataclass(frozen=True, slots=True, kw_only=True)
class NotEligible:
    """Why the chosen technician cannot take the job, with the codes of the review screen."""

    reasons: Sequence[Ineligibility]
    missing_skills: Sequence[str]
    expired_skills: Sequence[str]


def not_eligible(details: Mapping[str, object]) -> NotEligible:
    """From the details of ``TechnicianNotEligibleError``, also when a card has saved them."""

    def codes(name: str) -> list[str]:
        return [str(code) for code in cast("Sequence[object]", details.get(name, ()))]

    return NotEligible(
        reasons=[Ineligibility(code) for code in codes("reasons")],
        missing_skills=codes("missing_skills"),
        expired_skills=codes("expired_skills"),
    )


def is_decided(uow: UnitOfWork, review_id: UUID | None) -> bool:
    """Decided on its page, or in another chat."""
    return uow.reviews.decision(_review(uow, review_id).id) is not None


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewOnCard:
    id: UUID
    type: ApprovalType
    kind: ReviewKind | None
    decision: DecisionOutcome
    # Of the review now. The click sends it back, as the review screen does.
    version: int


def review_on_card(
    uow: UnitOfWork, review_id: UUID | None, content: Mapping[str, object]
) -> ReviewOnCard:
    review = _review(uow, review_id)
    return ReviewOnCard(
        id=review.id,
        type=review.approval_type,
        kind=review.kind,
        decision=outcome_of(content),
        version=review.version,
    )


_LABELS: Mapping[tuple[str, DecisionOutcome], str] = {
    (ApprovalType.COMPLAINT_REVIEW.value, DecisionOutcome.CHANGES_REQUESTED): (
        "Question to the customer"
    ),
    (REOPEN, DecisionOutcome.CHANGES_REQUESTED): "Question to the customer",
    (ApprovalType.REPORT_REVIEW.value, DecisionOutcome.CHANGES_REQUESTED): (
        "Question to the technician"
    ),
}


def decision_lines(content: Mapping[str, object]) -> Sequence[SavedLine]:
    """The admin's comment, whole. A decision without one has no lines."""
    comment = comment_of(content)
    if comment is None:
        return []
    outcome = outcome_of(content)
    label = _LABELS.get(
        (str(content["review"]), outcome),
        "Reason" if outcome is DecisionOutcome.REJECTED else "Comment",
    )
    return [SavedLine(key="comment", label=label, value=comment)]


def _no_new_unit_of_work(_: ActorContext) -> UnitOfWork:
    raise RuntimeError("a decision on a card runs in the transaction of the card")


def decide_from_card(
    uow: UnitOfWork,
    actor: ActorContext,
    action: NewAction,
    expected_version: int,
) -> ActionEffect:
    """The use case of the review screen, without its own transaction. It checks everything
    again: the permission, that the review waits, the version, and the status."""
    review = _review(uow, action.approval_request_id)
    outcome = outcome_of(action.content)
    use_case = decision_for(review, outcome)(_no_new_unit_of_work)
    decision = DecisionInput(
        review_id=review.id,
        expected_version=expected_version,
        comment=comment_of(action.content),
    )
    if isinstance(use_case, ApproveAssignment):
        if action.technician_id is None:
            raise RuntimeError("an assignment always has a technician")
        use_case.decide_in(uow, actor, decision, technician_id=action.technician_id)
    elif isinstance(use_case, OrdinaryDecision):
        use_case.decide_in(uow, actor, decision)
    else:
        raise RuntimeError("every decision on a card can run in its transaction")
    return ActionEffect(outcome.value)
