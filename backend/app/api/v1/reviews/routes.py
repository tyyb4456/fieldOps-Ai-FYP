"""What an admin must decide (Doc 09 §11)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.reviews.schemas import (
    APPROVAL_TYPES,
    DECISIONS,
    AssignmentDecisionBody,
    DecisionBody,
    DecisionRecorded,
    PendingReviewItem,
    PendingReviewPage,
    ReviewDetailsOut,
    ReviewTypeFilter,
)
from app.application.reviews.assignment_decisions import ApproveAssignment, RejectAssignment
from app.application.reviews.decisions import DecisionInput
from app.application.reviews.ordinary import ordinary_decision
from app.application.reviews.read import GetReview, GetReviewType, ListPendingReviews
from app.common.exceptions import InvalidInputError

router = APIRouter(prefix="/reviews", tags=["reviews"])

_OUTCOMES = {verb: outcome for outcome, verb in DECISIONS.items()}


@router.get("/pending")
def list_pending_reviews(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    type: ReviewTypeFilter | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PendingReviewPage:
    """Complaints with a safety risk first, then the oldest."""
    rows = ListPendingReviews(uow).execute(
        actor,
        approval_type=None if type is None else APPROVAL_TYPES[type],
        after_id=decode_cursor(cursor),
        limit=limit + 1,
    )
    page = rows[:limit]
    return PendingReviewPage(
        items=[PendingReviewItem.of(row) for row in page],
        next_cursor=encode_cursor(page[-1].review.id) if len(rows) > limit else None,
    )


@router.get("/{review_id}")
def get_review(review_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> ReviewDetailsOut:
    return ReviewDetailsOut.of(GetReview(uow).execute(actor, review_id))


@router.post("/{review_id}/decision")
def decide(
    review_id: UUID,
    body: DecisionBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> DecisionRecorded:
    """For all reviews except assignments. A report cannot be rejected, only sent back. A
    request to cancel can only be approved or rejected."""
    approval_type = GetReviewType(uow).execute(actor, review_id)
    use_case = ordinary_decision(approval_type, _OUTCOMES[body.decision])
    if use_case is None:
        raise InvalidInputError(
            "This review does not allow this decision.", details={"type": approval_type}
        )
    decision = DecisionInput(
        review_id=review_id,
        expected_version=body.expected_version,
        comment=body.comment,
        customer_report=None if body.customer_report is None else body.customer_report.choices(),
    )
    result = use_case(uow).execute(actor, decision, idempotency_key=idempotency_key)
    return DecisionRecorded.of(result)


@router.post("/{review_id}/assignment-decision")
def decide_assignment(
    review_id: UUID,
    body: AssignmentDecisionBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> DecisionRecorded:
    """Returns `409 TECHNICIAN_NOT_ELIGIBLE` with the reasons if the rules no longer allow the
    chosen technician. After `reject`, a new review follows. After 3 rejections the review has
    `manual_selection`: then `reject` returns `409 MANUAL_SELECTION_REQUIRED`."""
    decision = DecisionInput(
        review_id=review_id, expected_version=body.expected_version, comment=body.comment
    )
    if body.technician_id is not None:
        result = ApproveAssignment(uow).execute(
            actor, decision, technician_id=body.technician_id, idempotency_key=idempotency_key
        )
    else:
        result = RejectAssignment(uow).execute(actor, decision, idempotency_key=idempotency_key)
    return DecisionRecorded.of(result)
