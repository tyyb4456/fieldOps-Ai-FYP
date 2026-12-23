"""What the admin asks about the work of the whole organization (Doc 09 §25.1, ADR 0012).

The screens and the Admin Agent call these same use cases. They change nothing and never start or
resume a lifecycle (Doc 06 §2.2).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import ClassVar
from uuid import UUID

from app.application.assignments.eligibility import find_eligible_technicians, job_requirements
from app.application.context import ActorContext
from app.application.investigations.ports import InvestigationRecord, RecommendationRecord
from app.application.operations.ports import (
    ActiveWorkOrder,
    ComplaintOrder,
    ComplaintStatistics,
    OperationalComplaint,
    OperationsFilter,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.reviews.ports import ReviewRecord
from app.application.work_orders.ports import WorkOrderRecord
from app.common.exceptions import InvalidInputError, NotFoundError
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import FINISHED
from app.domain.technicians.eligibility import EligibilityResult
from app.domain.technicians.ranking import RankedTechnician, rank_technicians
from app.domain.work_orders.enums import WorkOrderStatus

# A work order exists or is being made, and nobody has the job.
UNASSIGNED = (
    ComplaintStatus.APPROVED,
    ComplaintStatus.INVESTIGATION_IN_PROGRESS,
    ComplaintStatus.PENDING_ASSIGNMENT_APPROVAL,
)
OPEN = tuple(status for status in ComplaintStatus if status not in FINISHED)
ACTIVE_WORK = (
    WorkOrderStatus.ASSIGNED,
    WorkOrderStatus.IN_PROGRESS,
    WorkOrderStatus.AWAITING_COMPLETION_DETAILS,
    WorkOrderStatus.PENDING_REPORT_REVIEW,
)
# In hours. The owner has set no targets for a status, so the person asks with a number
# (ADR 0012).
WAITING_HOURS = 48
MOST_HOURS = 720
MOST_DAYS = 90
# Pending assignment reviews that are checked for a technician, and runs that are read.
_CHECKED_AT_MOST = 50


def _hours(hours: int) -> timedelta:
    if not 1 <= hours <= MOST_HOURS:
        raise InvalidInputError(
            f"Give a number of hours from 1 to {MOST_HOURS}.", details={"field": "hours"}
        )
    return timedelta(hours=hours)


class _Query:
    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work


class ListOperationalComplaints(_Query):
    def execute(
        self,
        actor: ActorContext,
        wanted: OperationsFilter,
        *,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[OperationalComplaint]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.operations.complaints(wanted, after_id=after_id, limit=limit)


class ListUnassignedComplaints(_Query):
    """Approved, and nobody has the job yet. The longest waiting first."""

    def execute(
        self, actor: ActorContext, *, after_id: UUID | None = None, limit: int
    ) -> Sequence[OperationalComplaint]:
        actor.require(self.required_permission)
        wanted = OperationsFilter(statuses=UNASSIGNED, order=ComplaintOrder.LONGEST_WAITING)
        return ListOperationalComplaints(self._open_unit_of_work).execute(
            actor, wanted, after_id=after_id, limit=limit
        )


class ListOverdueComplaints(_Query):
    """Open, and in the same status for more than ``hours``. The longest waiting first."""

    def execute(
        self,
        actor: ActorContext,
        *,
        hours: int = WAITING_HOURS,
        status: ComplaintStatus | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[OperationalComplaint]:
        actor.require(self.required_permission)
        if status is not None and status in FINISHED:
            raise InvalidInputError(
                "A finished complaint does not wait.", details={"field": "status"}
            )
        wanted = OperationsFilter(
            statuses=OPEN if status is None else (status,),
            unchanged_since=datetime.now(UTC) - _hours(hours),
            order=ComplaintOrder.LONGEST_WAITING,
        )
        return ListOperationalComplaints(self._open_unit_of_work).execute(
            actor, wanted, after_id=after_id, limit=limit
        )


class GetComplaintStatistics(_Query):
    def execute(self, actor: ActorContext, *, days: int = 7) -> ComplaintStatistics:
        actor.require(self.required_permission)
        if not 1 <= days <= MOST_DAYS:
            raise InvalidInputError(
                f"Give a number of days from 1 to {MOST_DAYS}.", details={"field": "days"}
            )
        with self._open_unit_of_work(actor) as uow:
            return uow.operations.statistics(since=datetime.now(UTC) - timedelta(days=days))


class ListActiveWorkOrders(_Query):
    """Jobs that a technician has, the newest first."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_READ_ALL

    def execute(
        self,
        actor: ActorContext,
        *,
        status: WorkOrderStatus | None = None,
        technician_id: UUID | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[ActiveWorkOrder]:
        actor.require(self.required_permission)
        if status is not None and status not in ACTIVE_WORK:
            raise InvalidInputError(
                "Choose the status of a job that a technician has.", details={"field": "status"}
            )
        with self._open_unit_of_work(actor) as uow:
            return uow.operations.work_orders(
                ACTIVE_WORK if status is None else (status,),
                technician_id=technician_id,
                after_id=after_id,
                limit=limit,
            )


class BlockedReason(StrEnum):
    # An assignment review waits, and no technician can take the job now.
    NOBODY_ELIGIBLE = "nobody_eligible"
    # The lifecycle stopped with an error. An operator recovers it (`workflows recover`).
    WORKFLOW_FAILED = "workflow_failed"
    # The reconciler has found the lifecycle stalled, and it has not moved since.
    WORKFLOW_STALLED = "workflow_stalled"
    # The customer was asked a question and has not answered for ``hours``.
    WAITING_FOR_CUSTOMER = "waiting_for_customer"
    # The technician has reported that they cannot go on. Their words are on the complaint.
    TECHNICIAN_BLOCKED = "technician_blocked"


@dataclass(frozen=True, slots=True, kw_only=True)
class BlockedComplaint:
    complaint: OperationalComplaint
    why: BlockedReason
    since: datetime
    error_code: str | None = None


class ListBlockedComplaints(_Query):
    """What does not go on without somebody. The longest blocked first, at most ``limit``."""

    def execute(
        self, actor: ActorContext, *, hours: int = WAITING_HOURS, limit: int
    ) -> Sequence[BlockedComplaint]:
        actor.require(self.required_permission)
        waiting_since = datetime.now(UTC) - _hours(hours)
        found: dict[UUID, tuple[BlockedReason, datetime, str | None]] = {}
        with self._open_unit_of_work(actor) as uow:
            for run in uow.operations.troubled_runs(limit=_CHECKED_AT_MOST):
                why = BlockedReason.WORKFLOW_STALLED
                if run.failed:
                    why = BlockedReason.WORKFLOW_FAILED
                found[run.complaint_id] = (why, run.since, run.error_code)
            if Permission.ASSIGNMENT_APPROVE in actor.permissions:
                for review in self._nobody_eligible(uow):
                    found.setdefault(
                        review.complaint_id,
                        (BlockedReason.NOBODY_ELIGIBLE, review.created_at, None),
                    )
            blocked_work = uow.operations.complaints(
                OperationsFilter(is_blocked=True, order=ComplaintOrder.LONGEST_WAITING),
                after_id=None,
                limit=_CHECKED_AT_MOST,
            )
            for complaint in blocked_work:
                if complaint.blocker is not None:
                    found.setdefault(
                        complaint.id,
                        (BlockedReason.TECHNICIAN_BLOCKED, complaint.blocker.reported_at, None),
                    )
            waiting = uow.operations.complaints(
                OperationsFilter(
                    statuses=(ComplaintStatus.AWAITING_CUSTOMER_INFO,),
                    unchanged_since=waiting_since,
                    order=ComplaintOrder.LONGEST_WAITING,
                ),
                after_id=None,
                limit=_CHECKED_AT_MOST,
            )
            for complaint in waiting:
                found.setdefault(
                    complaint.id,
                    (BlockedReason.WAITING_FOR_CUSTOMER, complaint.status_changed_at, None),
                )
            complaints = uow.operations.complaints_by_id(list(found))
        blocked = [
            BlockedComplaint(complaint=complaints[id_], why=why, since=since, error_code=code)
            for id_, (why, since, code) in found.items()
            if id_ in complaints
        ]
        blocked.sort(key=lambda one: (one.since, one.complaint.reference))
        return blocked[:limit]

    @staticmethod
    def _nobody_eligible(uow: UnitOfWork) -> list[ReviewRecord]:
        now = datetime.now(UTC)
        found = []
        pending = uow.reviews.pending(
            {ApprovalType.ASSIGNMENT_REVIEW}, after_id=None, limit=_CHECKED_AT_MOST
        )
        for one in pending:
            review = one.review
            if review.work_order_id is None:
                continue
            work_order = uow.work.get(review.work_order_id)
            job = job_requirements(uow, uow.lifecycle.get(review.complaint_id), work_order)
            if not find_eligible_technicians(uow, job, now=now).eligible:
                found.append(review)
        return found


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianRecommendations:
    """Who can do the complaint's open job, calculated now (Doc 09 §13.1)."""

    complaint_id: UUID
    complaint_reference: str
    work_order: WorkOrderRecord | None
    # None without an open work order.
    technicians: EligibilityResult | None
    # The eligible ones, best fit first, with the rules of the recommendation (ADR 0011
    # decision 50).
    ranking: Sequence[RankedTechnician]
    # The newest assignment review of the work order, pending or decided.
    review: ReviewRecord | None
    # What the workflow proposed for that review: the record, with the facts of its time.
    recommendation: RecommendationRecord | None
    investigation: InvestigationRecord | None
    calculated_at: datetime


class GetTechnicianRecommendations(_Query):
    required_permission: ClassVar[Permission] = Permission.ASSIGNMENT_APPROVE

    def execute(self, actor: ActorContext, complaint_id: UUID) -> TechnicianRecommendations:
        actor.require(self.required_permission)
        now = datetime.now(UTC)
        with self._open_unit_of_work(actor) as uow:
            complaint = uow.lifecycle.get(complaint_id)
            work_order_id = uow.operations.open_work_order_id(complaint.id)
            work_order = None if work_order_id is None else uow.work.get(work_order_id)
            if work_order is None:
                return TechnicianRecommendations(
                    complaint_id=complaint.id,
                    complaint_reference=complaint.reference,
                    work_order=None,
                    technicians=None,
                    ranking=(),
                    review=None,
                    recommendation=None,
                    investigation=None,
                    calculated_at=now,
                )
            technicians = find_eligible_technicians(
                uow, job_requirements(uow, complaint, work_order), now=now
            )
            review = uow.reviews.latest(complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
            if review is not None and review.work_order_id != work_order.id:
                review = None
            recommendation = (
                None
                if review is None or review.recommendation_id is None
                else uow.artifacts.recommendation(review.recommendation_id)
            )
            return TechnicianRecommendations(
                complaint_id=complaint.id,
                complaint_reference=complaint.reference,
                work_order=work_order,
                technicians=technicians,
                ranking=rank_technicians(technicians.eligible, now=now),
                review=review,
                recommendation=recommendation,
                investigation=uow.artifacts.investigation_for(work_order.id),
                calculated_at=now,
            )


class GetOperationalComplaint(_Query):
    """One complaint as the lists show it, with its open work order and technician."""

    def execute(self, actor: ActorContext, complaint_id: UUID) -> OperationalComplaint:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            found = uow.operations.complaints_by_id([complaint_id])
        if complaint_id not in found:
            raise NotFoundError()
        return found[complaint_id]


class GetComplaintInvestigation(_Query):
    """The investigation of the complaint's open work order, or of its newest one."""

    def execute(self, actor: ActorContext, complaint_id: UUID) -> InvestigationRecord | None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            complaint = uow.lifecycle.get(complaint_id)
            work_order_id = uow.operations.open_work_order_id(complaint.id)
            if work_order_id is None:
                finished = uow.work.completed_for(complaint.id)
                work_order_id = finished[-1].id if finished else None
            return None if work_order_id is None else uow.artifacts.investigation_for(work_order_id)
