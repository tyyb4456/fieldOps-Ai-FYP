"""Work orders as a technician or an admin sees them (Doc 09 §12)."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintView
from app.application.context import ActorContext
from app.application.information_requests.actions import for_reader
from app.application.information_requests.ports import InformationRequestRecord
from app.application.investigations.ports import InvestigationRecord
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
from app.domain.work_orders.enums import CompletionOutcome, WorkOrderStatus
from app.domain.work_orders.rules import (
    WorkOrderAction,
    admin_actions,
    can_edit_required_skills,
    technician_actions,
)


def _actions(
    actor: ActorContext,
    work_order: WorkOrderRecord,
    assignment: AssignmentRecord | None,
    reports: Sequence[SubmissionRecord],
) -> list[WorkOrderAction]:
    """A person can be an admin and the technician of this job at the same time."""
    actions = []
    if Permission.ASSIGNMENT_PROPOSE in actor.permissions and can_edit_required_skills(
        work_order.status
    ):
        actions.append(WorkOrderAction.EDIT_REQUIRED_SKILLS)
    if assignment is None:
        return actions
    if (
        Permission.WORK_ORDER_UPDATE_ASSIGNED in actor.permissions
        and assignment.technician_user_id == actor.user_id
    ):
        actions += technician_actions(work_order.status)
    if Permission.ASSIGNMENT_REJECT in actor.permissions:
        last = reports[-1].content.outcome if reports else None
        actions += admin_actions(work_order.status, not_fixed=last is CompletionOutcome.NOT_FIXED)
    return actions


@dataclass(frozen=True, slots=True, kw_only=True)
class AssignedJob:
    work_order: WorkOrderRecord
    complaint: ComplaintView
    allowed_actions: Sequence[WorkOrderAction]


class ListAssignedWorkOrders:
    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_READ_ASSIGNED

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        *,
        statuses: Collection[WorkOrderStatus] | None = None,
        reference: str | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[AssignedJob]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return [
                AssignedJob(
                    work_order=work_order,
                    complaint=uow.lifecycle.view(work_order.complaint_id),
                    allowed_actions=_actions(
                        actor,
                        work_order,
                        uow.work.open_assignment(work_order.id),
                        uow.work.submissions(work_order.id),
                    ),
                )
                for work_order in uow.work.assigned_page(
                    statuses=statuses, reference=reference, after_id=after_id, limit=limit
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
    allowed_actions: Sequence[WorkOrderAction]
    # Advice from before the assignment. It decides nothing.
    investigation: InvestigationRecord | None = None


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
            assignment = uow.work.open_assignment(work_order_id)
            reports = uow.work.submissions(work_order_id)
            return WorkOrderDetails(
                work_order=work_order,
                complaint=uow.lifecycle.view(work_order.complaint_id),
                required_skills=uow.work.required_skills(work_order_id),
                assignment=assignment,
                history=uow.work.assignments(work_order_id)
                if Permission.WORK_ORDER_READ_ALL in actor.permissions
                else (),
                updates=uow.work.updates(work_order_id),
                reports=reports,
                open_requests=[
                    for_reader(actor, request)
                    for request in uow.information_requests.page(
                        status=InformationRequestStatus.OPEN, work_order_id=work_order_id, limit=10
                    )
                ],
                allowed_actions=_actions(actor, work_order, assignment, reports),
                investigation=uow.artifacts.investigation_for(work_order_id),
            )
