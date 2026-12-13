"""Complaints: create, list, details, timeline (Doc 09 §10)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.complaints.schemas import (
    ComplaintCreate,
    ComplaintCreated,
    ComplaintDetailsOut,
    ComplaintItem,
    ComplaintPage,
    TimelineItem,
    TimelinePage,
)
from app.application.complaints.create import CreateComplaint, NewComplaint
from app.application.complaints.read import GetComplaint, GetComplaintTimeline, ListComplaints
from app.domain.complaints.enums import ComplaintStatus

router = APIRouter(prefix="/complaints", tags=["complaints"])

Limit = Annotated[int, Query(ge=1, le=100)]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_complaint(
    body: ComplaintCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> ComplaintCreated:
    """Returns `409 POSSIBLE_DUPLICATE` with candidates when the problem may be known already."""
    created = CreateComplaint(uow).execute(
        actor,
        NewComplaint(
            description=body.description,
            asset_id=body.asset_id,
            customer_account_id=body.customer_account_id,
            symptoms=body.symptoms,
            severity=body.severity,
            confirm_not_duplicate=body.confirm_not_duplicate,
            follow_up_of_complaint_id=body.follow_up_of_complaint_id,
        ),
        idempotency_key=idempotency_key,
    )
    return ComplaintCreated(
        complaint_id=created.complaint_id,
        display_reference=created.reference,
        status=created.status,
        created_at=created.created_at,
    )


@router.get("")
def list_complaints(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    status: ComplaintStatus | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> ComplaintPage:
    """Newest first. Everyone gets only the complaints they may see."""
    rows = ListComplaints(uow).execute(
        actor, status=status, after_id=decode_cursor(cursor), limit=limit + 1
    )
    page = rows[:limit]
    return ComplaintPage(
        items=[ComplaintItem.of(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )


@router.get("/{complaint_id}")
def get_complaint(
    complaint_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> ComplaintDetailsOut:
    return ComplaintDetailsOut.of_details(GetComplaint(uow).execute(actor, complaint_id))


@router.get("/{complaint_id}/timeline")
def get_timeline(
    complaint_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    cursor: str | None = None,
    limit: Limit = 25,
) -> TimelinePage:
    """Oldest first."""
    rows = GetComplaintTimeline(uow).execute(
        actor, complaint_id, after_id=decode_cursor(cursor), limit=limit + 1
    )
    page = rows[:limit]
    return TimelinePage(
        items=[TimelineItem.of(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )
