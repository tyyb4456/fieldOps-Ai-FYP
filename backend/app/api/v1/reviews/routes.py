"""What an admin must decide (Doc 09 §11)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.reviews.schemas import (
    APPROVAL_TYPES,
    Decision,
    DecisionBody,
    DecisionRecorded,
    PendingReviewItem,
    PendingReviewPage,
    ReviewDetailsOut,
    ReviewTypeFilter,
)
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    DecisionInput,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.read import GetReview, ListPendingReviews

router = APIRouter(prefix="/reviews", tags=["reviews"])

_USE_CASES: dict[
    Decision, type[ApproveComplaint] | type[RejectComplaint] | type[RequestComplaintChanges]
] = {
    Decision.APPROVE: ApproveComplaint,
    Decision.REJECT: RejectComplaint,
    Decision.REQUEST_CHANGES: RequestComplaintChanges,
}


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
    decision = DecisionInput(
        review_id=review_id, expected_version=body.expected_version, comment=body.comment
    )
    result = _USE_CASES[body.decision](uow).execute(
        actor, decision, idempotency_key=idempotency_key
    )
    return DecisionRecorded.of(result)
