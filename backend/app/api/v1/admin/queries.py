"""The admin's operational lists and numbers (Doc 09 §13.1, §25.1).

The Admin Agent's tools call the same use cases.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.api.dependencies.context import CurrentActor, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.reviews.schemas import (
    AssignmentCandidates,
    AttemptOut,
    RankReasonOut,
    TechnicianAssessment,
    ranked_out,
)
from app.api.v1.work_orders.investigation import InvestigationOut, investigation_out
from app.application.operations.ports import (
    ActiveWorkOrder,
    ComplaintOrder,
    OpenBlocker,
    OperationalComplaint,
    OperationsFilter,
)
from app.application.operations.queries import (
    MOST_DAYS,
    MOST_HOURS,
    WAITING_HOURS,
    BlockedReason,
    GetComplaintStatistics,
    GetTechnicianRecommendations,
    ListActiveWorkOrders,
    ListBlockedComplaints,
    ListOperationalComplaints,
    ListOverdueComplaints,
    ListUnassignedComplaints,
)
from app.domain.approvals.attempts import REJECTION_CAP
from app.domain.approvals.enums import ApprovalStatus
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity
from app.domain.work_orders.enums import BlockerReason, WorkOrderStatus

router = APIRouter(prefix="/admin", tags=["admin"])
recommendations_router = APIRouter(prefix="/complaints", tags=["admin"])

Hours = Annotated[int, Query(ge=1, le=MOST_HOURS)]
# The customer gave no severity.
NOT_GIVEN = "not_given"


class OpenBlockerOut(BaseModel):
    reason: BlockerReason
    description: str = Field(description="In the technician's words.")
    reported_at: datetime

    @classmethod
    def of(cls, blocker: OpenBlocker) -> Self:
        return cls(
            reason=blocker.reason,
            description=blocker.description,
            reported_at=blocker.reported_at,
        )


class OperationalComplaintOut(BaseModel):
    complaint_id: UUID
    reference: str
    status: ComplaintStatus
    priority: Priority
    severity: Severity | None
    account_name: str
    asset_type: str | None
    description: str
    created_at: datetime
    status_changed_at: datetime = Field(description="When it got its current status.")
    work_order_reference: str | None = Field(description="Of the open work order.")
    technician_name: str | None = Field(description="Who has the open work order.")
    blocker: OpenBlockerOut | None = Field(description="Why the technician cannot go on.")

    @classmethod
    def of(cls, found: OperationalComplaint) -> Self:
        return cls(
            complaint_id=found.id,
            reference=found.reference,
            status=found.status,
            priority=found.priority,
            severity=found.severity,
            account_name=found.account_name,
            asset_type=found.asset_type,
            description=found.description,
            created_at=found.created_at,
            status_changed_at=found.status_changed_at,
            work_order_reference=found.work_order_reference,
            technician_name=found.technician_name,
            blocker=None if found.blocker is None else OpenBlockerOut.of(found.blocker),
        )


class OperationalComplaintPage(BaseModel):
    items: list[OperationalComplaintOut]
    next_cursor: str | None


def _page(rows: list[OperationalComplaint], limit: int) -> OperationalComplaintPage:
    page = rows[:limit]
    return OperationalComplaintPage(
        items=[OperationalComplaintOut.of(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )


@router.get("/complaints")
def list_operational_complaints(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    complaint_status: Annotated[ComplaintStatus | None, Query(alias="status")] = None,
    priority: Priority | None = None,
    severity: Severity | None = None,
    overdue_hours: Annotated[
        int | None,
        Query(ge=1, le=MOST_HOURS, description="Only those in their status for longer."),
    ] = None,
    q: SearchText = None,
    sort: ComplaintOrder = ComplaintOrder.NEWEST,
    cursor: str | None = None,
    limit: Limit = 25,
) -> OperationalComplaintPage:
    """All complaints of the organization, with their open work order and its technician."""
    wanted = OperationsFilter(
        statuses=None if complaint_status is None else (complaint_status,),
        priority=priority,
        severity=severity,
        unchanged_since=None
        if overdue_hours is None
        else datetime.now(UTC) - timedelta(hours=overdue_hours),
        text=q,
        order=sort,
    )
    rows = ListOperationalComplaints(uow).execute(
        actor, wanted, after_id=decode_cursor(cursor), limit=limit + 1
    )
    return _page(list(rows), limit)


@router.get("/complaints/unassigned")
def list_unassigned_complaints(
    actor: CurrentActor, uow: UnitOfWorkFactoryDep, cursor: str | None = None, limit: Limit = 25
) -> OperationalComplaintPage:
    """Approved, and no technician has the job yet. The longest waiting first."""
    rows = ListUnassignedComplaints(uow).execute(
        actor, after_id=decode_cursor(cursor), limit=limit + 1
    )
    return _page(list(rows), limit)


@router.get("/complaints/overdue")
def list_overdue_complaints(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    hours: Hours = WAITING_HOURS,
    complaint_status: Annotated[ComplaintStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> OperationalComplaintPage:
    """Open, and in the same status for more than `hours`. The longest waiting first."""
    rows = ListOverdueComplaints(uow).execute(
        actor, hours=hours, status=complaint_status, after_id=decode_cursor(cursor), limit=limit + 1
    )
    return _page(list(rows), limit)


class BlockedComplaintOut(BaseModel):
    complaint: OperationalComplaintOut
    why: BlockedReason
    since: datetime
    error_code: str | None = Field(description="Only when the workflow failed: its class.")


class BlockedComplaints(BaseModel):
    items: list[BlockedComplaintOut] = Field(description="The longest blocked first.")


@router.get("/complaints/blocked")
def list_blocked_complaints(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    hours: Annotated[
        int, Query(ge=1, le=MOST_HOURS, description="For a question to the customer.")
    ] = WAITING_HOURS,
    limit: Limit = 25,
) -> BlockedComplaints:
    """What does not go on without somebody: nobody can take the job, the workflow failed or
    stalled, the technician cannot go on, or the customer has not answered for `hours`."""
    found = ListBlockedComplaints(uow).execute(actor, hours=hours, limit=limit)
    return BlockedComplaints(
        items=[
            BlockedComplaintOut(
                complaint=OperationalComplaintOut.of(one.complaint),
                why=one.why,
                since=one.since,
                error_code=one.error_code,
            )
            for one in found
        ]
    )


class ComplaintStatisticsOut(BaseModel):
    days: int
    open_by_status: dict[ComplaintStatus, int] = Field(description="Every open status, also 0.")
    open_by_priority: dict[Priority, int]
    open_by_severity: dict[str, int] = Field(
        description=f"Every severity, and `{NOT_GIVEN}` when the customer gave none."
    )
    reported: int = Field(description="In the last `days`.")
    completed: int
    cancelled: int
    rejected: int


@router.get("/complaints/statistics")
def get_complaint_statistics(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    days: Annotated[int, Query(ge=1, le=MOST_DAYS)] = 7,
) -> ComplaintStatisticsOut:
    found = GetComplaintStatistics(uow).execute(actor, days=days)
    return ComplaintStatisticsOut(
        days=days,
        open_by_status=dict(found.open_by_status),
        open_by_priority=dict(found.open_by_priority),
        open_by_severity={
            (NOT_GIVEN if severity is None else severity.value): number
            for severity, number in found.open_by_severity.items()
        },
        reported=found.reported,
        completed=found.completed,
        cancelled=found.cancelled,
        rejected=found.rejected,
    )


class WorkOrderItemOut(BaseModel):
    work_order_id: UUID
    display_reference: str
    status: WorkOrderStatus
    complaint_id: UUID
    complaint_reference: str
    priority: Priority
    severity: Severity | None
    account_name: str
    technician_id: UUID | None
    technician_name: str | None
    created_at: datetime
    started_at: datetime | None
    updated_at: datetime

    @classmethod
    def of(cls, found: ActiveWorkOrder) -> Self:
        return cls(
            work_order_id=found.id,
            display_reference=found.reference,
            status=found.status,
            complaint_id=found.complaint_id,
            complaint_reference=found.complaint_reference,
            priority=found.priority,
            severity=found.severity,
            account_name=found.account_name,
            technician_id=found.technician_id,
            technician_name=found.technician_name,
            created_at=found.created_at,
            started_at=found.started_at,
            updated_at=found.updated_at,
        )


class WorkOrderItemPage(BaseModel):
    items: list[WorkOrderItemOut]
    next_cursor: str | None


@router.get("/work-orders")
def list_active_work_orders(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    work_order_status: Annotated[WorkOrderStatus | None, Query(alias="status")] = None,
    technician_id: UUID | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> WorkOrderItemPage:
    """Jobs that a technician has, newest first."""
    rows = ListActiveWorkOrders(uow).execute(
        actor,
        status=work_order_status,
        technician_id=technician_id,
        after_id=decode_cursor(cursor),
        limit=limit + 1,
    )
    page = rows[:limit]
    return WorkOrderItemPage(
        items=[WorkOrderItemOut.of(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )


class AssignmentReviewOut(BaseModel):
    review_id: UUID
    status: ApprovalStatus
    version: int
    attempt: AttemptOut | None
    manual_selection: bool


class RecommendedOut(BaseModel):
    technician_id: UUID
    rank: int
    rank_reasons: list[RankReasonOut]


class SavedRecommendationOut(BaseModel):
    """What the workflow proposed for the review, with the facts of its time."""

    recommendation_id: UUID
    ranking_version: str
    candidates: list[RecommendedOut]
    warnings: list[str]
    created_at: datetime


class TechnicianRecommendationsOut(BaseModel):
    complaint_id: UUID
    complaint_reference: str
    work_order_id: UUID | None = Field(description="Null when the complaint has no open job.")
    work_order_reference: str | None
    work_order_status: WorkOrderStatus | None
    calculated_at: datetime
    technicians: AssignmentCandidates | None = Field(
        description="Calculated now, best fit first. The decision checks again."
    )
    review: AssignmentReviewOut | None = Field(
        description="The newest assignment review of the open job."
    )
    recommendation: SavedRecommendationOut | None
    investigation: InvestigationOut | None


@recommendations_router.get("/{complaint_id}/technician-recommendations")
def get_technician_recommendations(
    complaint_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> TechnicianRecommendationsOut:
    """Who can do the complaint's open job now, ranked with the rules of the recommendation."""
    found = GetTechnicianRecommendations(uow).execute(actor, complaint_id)
    work_order, review, saved = found.work_order, found.review, found.recommendation
    return TechnicianRecommendationsOut(
        complaint_id=found.complaint_id,
        complaint_reference=found.complaint_reference,
        work_order_id=None if work_order is None else work_order.id,
        work_order_reference=None if work_order is None else work_order.reference,
        work_order_status=None if work_order is None else work_order.status,
        calculated_at=found.calculated_at,
        technicians=None
        if found.technicians is None
        else AssignmentCandidates(
            eligible=ranked_out(found.technicians, found.ranking),
            not_eligible=[TechnicianAssessment.of(a) for a in found.technicians.not_eligible],
            warnings=list(found.technicians.warnings),
        ),
        review=None
        if review is None
        else AssignmentReviewOut(
            review_id=review.id,
            status=review.status,
            version=review.version,
            attempt=None
            if review.attempt is None
            else AttemptOut(number=review.attempt, of=REJECTION_CAP),
            manual_selection=review.manual_selection,
        ),
        recommendation=None
        if saved is None
        else SavedRecommendationOut(
            recommendation_id=saved.id,
            ranking_version=saved.ranking_version,
            candidates=[
                RecommendedOut(
                    technician_id=one.technician_id,
                    rank=one.rank,
                    rank_reasons=[RankReasonOut(code=r.code, count=r.count) for r in one.reasons],
                )
                for one in saved.candidates
            ],
            warnings=list(saved.warnings),
            created_at=saved.created_at,
        ),
        investigation=investigation_out(found.investigation),
    )
