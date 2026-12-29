"""The admin's operational questions in SQL (Doc 09 §25.1).

Complaints and work orders are read through the visibility rule of ``operations.py``, so an actor
without the right to all complaints finds nothing here.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, tuple_
from sqlalchemy.orm import Session

from app.application.context import ActorContext
from app.application.operations.ports import (
    ActiveWorkOrder,
    ComplaintOrder,
    ComplaintStatistics,
    OpenBlocker,
    OperationalComplaint,
    OperationsFilter,
    TroubledRun,
)
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity
from app.domain.lifecycle import FINISHED, UNFINISHED
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.work_orders.rules import CLOSED_WORK
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import (
    Asset,
    AssetType,
    Complaint,
    CustomerAccount,
    TechnicianAssignment,
    TechnicianProfile,
    User,
    WorkflowRun,
    WorkOrder,
    WorkOrderBlocker,
)
from app.infrastructure.execution.recovery import MOVING
from app.infrastructure.repositories.operations import ComplaintRepository, WorkOrderRepository
from app.infrastructure.repositories.technicians import OPEN_ASSIGNMENTS


class SqlOperationalQueries:
    """Implements ``OperationalQueries``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._organization_id = actor.organization_id
        self._complaints = ComplaintRepository(session, actor)
        self._work_orders = WorkOrderRepository(session, actor)

    # --- Complaints -------------------------------------------------------------------------

    def _open_work(self) -> Any:
        """The open work order of each complaint, the technician who has it, and the one
        blocker that can be open."""
        return (
            select(
                WorkOrder.complaint_id.label("complaint_id"),
                WorkOrder.reference.label("reference"),
                User.display_name.label("technician_name"),
                WorkOrderBlocker.reason.label("blocker_reason"),
                WorkOrderBlocker.description.label("blocker_description"),
                WorkOrderBlocker.created_at.label("blocker_reported_at"),
            )
            .outerjoin(
                WorkOrderBlocker,
                and_(
                    WorkOrderBlocker.organization_id == WorkOrder.organization_id,
                    WorkOrderBlocker.work_order_id == WorkOrder.id,
                    WorkOrderBlocker.ended_at.is_(None),
                ),
            )
            .outerjoin(
                TechnicianAssignment,
                and_(
                    TechnicianAssignment.organization_id == WorkOrder.organization_id,
                    TechnicianAssignment.work_order_id == WorkOrder.id,
                    TechnicianAssignment.status.in_(OPEN_ASSIGNMENTS),
                ),
            )
            .outerjoin(
                TechnicianProfile,
                TechnicianProfile.id == TechnicianAssignment.technician_profile_id,
            )
            .outerjoin(User, User.id == TechnicianProfile.user_id)
            .where(
                WorkOrder.organization_id == self._organization_id,
                WorkOrder.status.not_in(CLOSED_WORK),
            )
            .subquery()
        )

    def _listed(self, *, only_blocked: bool = False) -> Select[Any]:
        work = self._open_work()
        statement = self._with_work(work)
        if only_blocked:
            statement = statement.where(work.c.blocker_reason.is_not(None))
        return statement

    def _with_work(self, work: Any) -> Select[Any]:
        return (
            self._complaints.query()
            .with_only_columns(
                Complaint,
                CustomerAccount.name,
                AssetType.name,
                work.c.reference,
                work.c.technician_name,
                work.c.blocker_reason,
                work.c.blocker_description,
                work.c.blocker_reported_at,
            )
            .join(CustomerAccount, CustomerAccount.id == Complaint.customer_account_id)
            .outerjoin(Asset, Asset.id == Complaint.asset_id)
            .outerjoin(AssetType, AssetType.id == Asset.asset_type_id)
            .outerjoin(work, work.c.complaint_id == Complaint.id)
        )

    @staticmethod
    def _complaint(row: Any) -> OperationalComplaint:
        complaint, account_name, asset_type, work_order_reference, technician_name = row[:5]
        reason, description, reported_at = row[5:]
        return OperationalComplaint(
            id=complaint.id,
            reference=complaint.reference,
            status=complaint.status,
            priority=complaint.priority,
            severity=complaint.severity,
            account_name=account_name,
            asset_type=asset_type,
            description=complaint.description,
            created_at=complaint.created_at,
            status_changed_at=complaint.status_changed_at,
            work_order_reference=work_order_reference,
            technician_name=technician_name,
            blocker=None
            if reason is None
            else OpenBlocker(reason=reason, description=description, reported_at=reported_at),
        )

    def complaints(
        self, wanted: OperationsFilter, *, after_id: UUID | None, limit: int
    ) -> Sequence[OperationalComplaint]:
        statement = self._listed(only_blocked=wanted.is_blocked)
        if wanted.statuses is not None:
            statement = statement.where(Complaint.status.in_(wanted.statuses))
        if wanted.priority is not None:
            statement = statement.where(Complaint.priority == wanted.priority)
        if wanted.severity is not None:
            statement = statement.where(Complaint.severity == wanted.severity)
        if wanted.unchanged_since is not None:
            statement = statement.where(Complaint.status_changed_at < wanted.unchanged_since)
        if wanted.reference is not None:
            statement = statement.where(Complaint.reference == wanted.reference)
        if wanted.text is not None:
            searched = (Complaint.reference, Complaint.description, CustomerAccount.name)
            statement = statement.where(
                or_(*(column.icontains(wanted.text, autoescape=True) for column in searched))
            )
        if wanted.order is ComplaintOrder.LONGEST_WAITING:
            key: tuple[Any, ...] = (Complaint.status_changed_at, Complaint.id)
            order: tuple[Any, ...] = (Complaint.status_changed_at, Complaint.id)
            later = True
        else:
            key = (Complaint.created_at, Complaint.id)
            order = (Complaint.created_at.desc(), Complaint.id.desc())
            later = False
        if after_id is not None:
            # Through the same visibility rule: a foreign ID in the cursor finds nothing.
            position = (
                self._complaints.query()
                .where(Complaint.id == after_id)
                .with_only_columns(*key)
                .correlate(None)
                .scalar_subquery()
            )
            statement = statement.where(
                tuple_(*key) > position if later else tuple_(*key) < position
            )
        rows = self._session.execute(statement.order_by(*order).limit(limit))
        return [self._complaint(row) for row in rows]

    def complaints_by_id(self, ids: Collection[UUID]) -> Mapping[UUID, OperationalComplaint]:
        if not ids:
            return {}
        rows = self._session.execute(self._listed().where(Complaint.id.in_(ids)))
        return {found.id: found for found in map(self._complaint, rows)}

    def statistics(self, *, since: datetime) -> ComplaintStatistics:
        visible = self._complaints.query()
        open_ = Complaint.status.in_(UNFINISHED)

        def counted(column: Any) -> dict[Any, int]:
            statement = (
                visible.with_only_columns(column, func.count()).where(open_).group_by(column)
            )
            return {value: number for value, number in self._session.execute(statement)}

        by_status = counted(Complaint.status)
        by_priority = counted(Complaint.priority)
        by_severity = counted(Complaint.severity)

        def since_then(condition: ColumnElement[bool]) -> int:
            return (
                self._session.scalar(visible.with_only_columns(func.count()).where(condition)) or 0
            )

        return ComplaintStatistics(
            open_by_status={
                status: by_status.get(status, 0)
                for status in ComplaintStatus
                if status not in FINISHED
            },
            open_by_priority={priority: by_priority.get(priority, 0) for priority in Priority},
            open_by_severity={
                severity: by_severity.get(severity, 0) for severity in (*Severity, None)
            },
            reported=since_then(Complaint.created_at >= since),
            completed=since_then(
                (Complaint.status == ComplaintStatus.COMPLETED)
                & (Complaint.status_changed_at >= since)
            ),
            cancelled=since_then(
                (Complaint.status == ComplaintStatus.CANCELLED) & (Complaint.cancelled_at >= since)
            ),
            rejected=since_then(
                (Complaint.status == ComplaintStatus.REJECTED)
                & (Complaint.status_changed_at >= since)
            ),
        )

    def open_work_order_id(self, complaint_id: UUID) -> UUID | None:
        return self._session.scalar(
            self._work_orders.query()
            .with_only_columns(WorkOrder.id)
            .where(WorkOrder.complaint_id == complaint_id, WorkOrder.status.not_in(CLOSED_WORK))
        )

    # --- Work orders ------------------------------------------------------------------------

    def work_orders(
        self,
        statuses: Collection[WorkOrderStatus],
        *,
        technician_id: UUID | None,
        after_id: UUID | None,
        limit: int,
    ) -> Sequence[ActiveWorkOrder]:
        statement = (
            self._work_orders.query()
            .with_only_columns(
                WorkOrder,
                Complaint.reference,
                Complaint.priority,
                Complaint.severity,
                CustomerAccount.name,
                TechnicianAssignment.technician_profile_id,
                User.display_name,
            )
            .join(
                Complaint,
                and_(
                    Complaint.organization_id == WorkOrder.organization_id,
                    Complaint.id == WorkOrder.complaint_id,
                ),
            )
            .join(CustomerAccount, CustomerAccount.id == Complaint.customer_account_id)
            .outerjoin(
                TechnicianAssignment,
                and_(
                    TechnicianAssignment.organization_id == WorkOrder.organization_id,
                    TechnicianAssignment.work_order_id == WorkOrder.id,
                    TechnicianAssignment.status.in_(OPEN_ASSIGNMENTS),
                ),
            )
            .outerjoin(
                TechnicianProfile,
                TechnicianProfile.id == TechnicianAssignment.technician_profile_id,
            )
            .outerjoin(User, User.id == TechnicianProfile.user_id)
            .where(WorkOrder.status.in_(statuses))
        )
        if technician_id is not None:
            statement = statement.where(TechnicianAssignment.technician_profile_id == technician_id)
        if after_id is not None:
            position = (
                self._work_orders.query()
                .where(WorkOrder.id == after_id)
                .with_only_columns(WorkOrder.created_at, WorkOrder.id)
                .correlate(None)
                .scalar_subquery()
            )
            statement = statement.where(tuple_(WorkOrder.created_at, WorkOrder.id) < position)
        rows = self._session.execute(
            statement.order_by(WorkOrder.created_at.desc(), WorkOrder.id.desc()).limit(limit)
        )
        return [
            ActiveWorkOrder(
                id=work_order.id,
                reference=work_order.reference,
                status=work_order.status,
                complaint_id=work_order.complaint_id,
                complaint_reference=complaint_reference,
                priority=priority,
                severity=severity,
                account_name=account_name,
                technician_id=technician,
                technician_name=technician_name,
                created_at=work_order.created_at,
                started_at=work_order.started_at,
                updated_at=work_order.updated_at,
            )
            for (
                work_order,
                complaint_reference,
                priority,
                severity,
                account_name,
                technician,
                technician_name,
            ) in rows
        ]

    # --- Lifecycles -------------------------------------------------------------------------

    def troubled_runs(self, *, limit: int) -> Sequence[TroubledRun]:
        newest = (
            select(func.max(WorkflowRun.run_number))
            .where(
                WorkflowRun.organization_id == self._organization_id,
                WorkflowRun.complaint_id == Complaint.id,
            )
            .correlate(Complaint)
            .scalar_subquery()
        )
        failed = WorkflowRun.execution_status == WorkflowExecutionStatus.FAILED
        stalled = WorkflowRun.execution_status.in_(MOVING) & (WorkflowRun.recover_count > 0)
        open_complaints = (
            self._complaints.query()
            .with_only_columns(Complaint.id)
            .where(Complaint.status.in_(UNFINISHED))
        )
        statement = (
            select(WorkflowRun)
            .join(
                Complaint,
                and_(
                    Complaint.organization_id == WorkflowRun.organization_id,
                    Complaint.id == WorkflowRun.complaint_id,
                ),
            )
            .where(
                WorkflowRun.organization_id == self._organization_id,
                WorkflowRun.complaint_id.in_(open_complaints),
                WorkflowRun.run_number == newest,
                failed | stalled,
            )
            .order_by(WorkflowRun.updated_at, WorkflowRun.id)
            .limit(limit)
        )
        return [
            TroubledRun(
                complaint_id=run.complaint_id,
                failed=run.execution_status is WorkflowExecutionStatus.FAILED,
                error_code=run.last_error_code,
                since=run.updated_at,
            )
            for run in self._session.scalars(statement)
        ]
