"""Work orders as a technician or an admin sees them (Doc 09 §12)."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintView
from app.application.context import ActorContext
from app.application.information_requests.ports import InformationRequestRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.work_orders.ports import (
    AssignmentRecord,
    SubmissionRecord,
    WorkOrderRecord,
    WorkUpdateRecord,
)
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.technicians.eligibility import JobSkill
from app.domain.work_orders.enums import WorkOrderStatus


class ListAssignedWorkOrders:
    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_READ_ASSIGNED

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        *,
        statuses: Collection[WorkOrderStatus] | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[tuple[WorkOrderRecord, ComplaintView]]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return [
                (work_order, uow.lifecycle.view(work_order.complaint_id))
                for work_order in uow.work.assigned_page(
                    statuses=statuses, after_id=after_id, limit=limit
                )
            ]


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkOrderDetails:
    work_order: WorkOrderRecord
    complaint: ComplaintView
    required_skills: Sequence[JobSkill]
    # Who is responsible now.
    assignment: AssignmentRecord | None
    # Everyone who had the job, oldest first. Empty for technicians.
    history: Sequence[AssignmentRecord]
    # From every technician, so the next one can go on.
    updates: Sequence[WorkUpdateRecord]
    reports: Sequence[SubmissionRecord]
    # Open questions that the reader may see.
    open_requests: Sequence[InformationRequestRecord]


class GetWorkOrder:
    required_permission: ClassVar[frozenset[Permission]] = frozenset(
        {Permission.WORK_ORDER_READ_ASSIGNED, Permission.WORK_ORDER_READ_ALL}
    )

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, work_order_id: UUID) -> WorkOrderDetails:
        actor.require_any(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            work_order = uow.work.get(work_order_id)
            return WorkOrderDetails(
                work_order=work_order,
                complaint=uow.lifecycle.view(work_order.complaint_id),
                required_skills=uow.work.required_skills(work_order_id),
                assignment=uow.work.open_assignment(work_order_id),
                history=uow.work.assignments(work_order_id)
                if Permission.WORK_ORDER_READ_ALL in actor.permissions
                else (),
                updates=uow.work.updates(work_order_id),
                reports=uow.work.submissions(work_order_id),
                open_requests=uow.information_requests.page(
                    status=InformationRequestStatus.OPEN, work_order_id=work_order_id, limit=10
                ),
            )
