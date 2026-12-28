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
    BlockerRecord,
    SubmissionRecord,
    WorkOrderRecord,
    WorkUpdateRecord,
)
from app.application.work_orders.readiness import CompletionReadiness, readiness_of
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
    last_report: SubmissionRecord | None,
    blocker: BlockerRecord | None,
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
        actions += technician_actions(work_order.status, is_blocked=blocker is not None)
    if Permission.ASSIGNMENT_REJECT in actor.permissions:
        last = None if last_report is None else last_report.content.outcome
        actions += admin_actions(work_order.status, not_fixed=last is CompletionOutcome.NOT_FIXED)
    return actions


@dataclass(frozen=True, slots=True, kw_only=True)
class AssignedJob:
    work_order: WorkOrderRecord
    complaint: ComplaintView
    # Why the technician cannot go on. None: they can.
    blocker: BlockerRecord | None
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
            page = uow.work.assigned_page(
                statuses=statuses, reference=reference, after_id=after_id, limit=limit
            )
            # Never one by one: a page would ask the database more than 300 times (ADR 0016).
            ids = [work_order.id for work_order in page]
            complaints = uow.lifecycle.views({one.complaint_id for one in page})
            blockers = uow.work.open_blockers(ids)
            assignments = uow.work.open_assignments(ids)
            reports = uow.work.latest_submissions(ids)
            return [
                AssignedJob(
                    work_order=one,
                    complaint=complaints[one.complaint_id],
                    blocker=blockers.get(one.id),
                    allowed_actions=_actions(
                        actor,
                        one,
                        assignments.get(one.id),
                        reports.get(one.id),
                        blockers.get(one.id),
                    ),
                )
                for one in page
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
    # Every blocker, oldest first. At most one is open: the last one.
    blockers: Sequence[BlockerRecord]
    reports: Sequence[SubmissionRecord]
    # Open questions that the reader may see.
    open_requests: Sequence[InformationRequestRecord]
    allowed_actions: Sequence[WorkOrderAction]
    # Only for the technician who can send the report now.
    readiness: CompletionReadiness | None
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
            updates = uow.work.updates(work_order_id)
            blockers = uow.work.blockers(work_order_id)
            open_blocker = next((one for one in blockers if one.ended_at is None), None)
            last_report = reports[-1] if reports else None
            actions = _actions(actor, work_order, assignment, last_report, open_blocker)
            return WorkOrderDetails(
                work_order=work_order,
                complaint=uow.lifecycle.view(work_order.complaint_id),
                required_skills=uow.work.required_skills(work_order_id),
                assignment=assignment,
                history=uow.work.assignments(work_order_id)
                if Permission.WORK_ORDER_READ_ALL in actor.permissions
                else (),
                updates=updates,
                blockers=blockers,
                reports=reports,
                open_requests=[
                    for_reader(actor, request)
                    for request in uow.information_requests.page(
                        status=InformationRequestStatus.OPEN, work_order_id=work_order_id, limit=10
                    )
                ],
                allowed_actions=actions,
                readiness=readiness_of(updates, reports)
                if WorkOrderAction.SUBMIT_COMPLETION in actions
                else None,
                investigation=uow.artifacts.investigation_for(work_order_id),
            )
