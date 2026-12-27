"""Complaints, and what a customer does with them (Doc 09 §10, §27)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.complaints.schemas import (
    CancelBody,
    CancelOut,
    ComplaintCreate,
    ComplaintCreated,
    ComplaintDetailsOut,
    ComplaintPage,
    ComplaintState,
    CompletionReportList,
    CompletionReportOut,
    ListedComplaintOut,
    NoteCreate,
    NoteOut,
    ReopenBody,
    ResolutionBody,
    ResolutionOut,
    SimilarComplaintOut,
    SimilarComplaints,
    TimelineItem,
    TimelinePage,
)
from app.application.complaints.cancel import CancelComplaint
from app.application.complaints.create import (
    CheckSimilarComplaints,
    CreateComplaint,
    NewComplaint,
)
from app.application.complaints.notes import AddComplaintNote
from app.application.complaints.read import GetComplaint, GetComplaintTimeline, ListComplaints
from app.application.complaints.resolution import ConfirmResolution, ReopenComplaint
from app.application.completion_reports.read import ListCompletionReports
from app.domain.complaints.enums import ComplaintStatus, Priority

router = APIRouter(prefix="/complaints", tags=["complaints"])

Limit = Annotated[int, Query(ge=1, le=100)]
SearchText = Annotated[str | None, Query(max_length=100)]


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
    state: ComplaintState | None = None,
    priority: Priority | None = None,
    q: SearchText = None,
    mine: bool = False,
    cursor: str | None = None,
    limit: Limit = 25,
) -> ComplaintPage:
    """Newest first. Everyone gets only the complaints they may see. `mine` limits the list to
    the person's own customer accounts. `q` searches the reference, the description, and the
    customer. Customers cannot filter by `priority`."""
    rows = ListComplaints(uow).execute(
        actor,
        status=status,
        finished=None if state is None else state is ComplaintState.FINISHED,
        priority=priority,
        text=q,
        mine=mine,
        after_id=decode_cursor(cursor),
        limit=limit + 1,
    )
    page = rows[:limit]
    return ComplaintPage(
        items=[ListedComplaintOut.of_listed(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )


# Before "/{complaint_id}", which would take "similar" for an ID.
@router.get("/similar")
def list_similar_complaints(
    actor: CurrentActor, uow: UnitOfWorkFactoryDep, asset_id: UUID | None = None
) -> SimilarComplaints:
    """Complaints about the same equipment that may be the same problem."""
    similar = CheckSimilarComplaints(uow).execute(actor, asset_id)
    return SimilarComplaints(items=[SimilarComplaintOut.of(row) for row in similar])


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


@router.get("/{complaint_id}/reports")
def list_completion_reports(
    complaint_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> CompletionReportList:
    """What was done, for the customer. The newest first: there is one for each finished job, and
    none for jobs from before these reports existed. Not for technicians."""
    views = ListCompletionReports(uow).execute(actor, complaint_id)
    return CompletionReportList(items=[CompletionReportOut.of(view) for view in views])


@router.post("/{complaint_id}/notes", status_code=status.HTTP_201_CREATED)
def add_note(
    complaint_id: UUID,
    body: NoteCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> NoteOut:
    """Until the complaint is finished. Nothing is changed or deleted later."""
    note = AddComplaintNote(uow).execute(
        actor,
        complaint_id,
        body.body,
        evidence_ids=body.evidence_ids,
        idempotency_key=idempotency_key,
    )
    return NoteOut.of(note)


@router.post("/{complaint_id}/cancel")
def cancel_complaint(
    complaint_id: UUID,
    body: CancelBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> CancelOut:
    """Cancels at once, or asks an admin when work has started. `result` says which."""
    result = CancelComplaint(uow).execute(
        actor,
        complaint_id,
        reason=body.reason_text,
        expected_version=body.expected_version,
        idempotency_key=idempotency_key,
    )
    return CancelOut.of(result)


@router.post("/{complaint_id}/resolution")
def confirm_resolution(
    complaint_id: UUID,
    body: ResolutionBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> ResolutionOut:
    """The customer's answer to "Is it fixed?"."""
    result = ConfirmResolution(uow).execute(
        actor,
        complaint_id,
        body.outcome,
        comment=body.comment,
        evidence_ids=body.evidence_ids,
        expected_version=body.expected_version,
        idempotency_key=idempotency_key,
    )
    return ResolutionOut.of(result)


@router.post("/{complaint_id}/reopen")
def reopen_complaint(
    complaint_id: UUID,
    body: ReopenBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> ResolutionOut:
    """Returns `409 REOPEN_WINDOW_CLOSED` when it is too late."""
    result = ReopenComplaint(uow).execute(
        actor,
        complaint_id,
        reason=body.reason,
        evidence_ids=body.evidence_ids,
        expected_version=body.expected_version,
        idempotency_key=idempotency_key,
    )
    return ResolutionOut.of(result)
