"""One run of the workflow for the first pass, and one more for each reopen (Doc 03 §4.18).

A run is technical: it says which pass of a complaint the workflow is busy with. The status of
the complaint never depends on it.
"""

from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.workflow_runs.ports import Fence, WorkflowRunRecord
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import FINISHED
from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind

# Phase 7 stores the version of its graph here.
STAND_IN_VERSION = "stand-in"

_OPEN = (
    WorkflowExecutionStatus.PENDING,
    WorkflowExecutionStatus.RUNNING,
    WorkflowExecutionStatus.WAITING_FOR_HUMAN,
    WorkflowExecutionStatus.WAITING_FOR_EXTERNAL_INPUT,
)


def current_run_number(complaint: ComplaintRecord) -> int:
    """It follows from the complaint, so it needs no counter and no run that already exists."""
    return complaint.reopen_count + 1


class StartWorkflowRun:
    """The complaint and the run number are the key: an event that comes twice, or after the
    complaint has moved on, starts nothing."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        run_number: int,
        *,
        graph_version: str = STAND_IN_VERSION,
    ) -> UUID | None:
        """The ID of the run. None when this pass is already over."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            existing = uow.workflow_runs.find(complaint_id, run_number)
            if existing is not None:
                return existing.id
            if (
                current_run_number(complaint) != run_number
                or complaint.status in FINISHED
                or complaint.status is ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION
            ):
                return None
            run = uow.workflow_runs.start(
                complaint_id,
                run_number,
                WorkflowRunKind.INITIAL if run_number == 1 else WorkflowRunKind.REOPEN,
                graph_version=graph_version,
                # The stand-in has no executor that would say when it begins.
                execution_status=WorkflowExecutionStatus.RUNNING
                if graph_version == STAND_IN_VERSION
                else WorkflowExecutionStatus.PENDING,
            )
            uow.commit()
            return run.id


class FindWorkflowRun:
    """The run that an event of a complaint is for: the one with the event's number, or else
    the current pass."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, complaint_id: UUID, run_number: int | None = None
    ) -> WorkflowRunRecord | None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            complaint = uow.lifecycle.get(complaint_id)
            number = current_run_number(complaint) if run_number is None else run_number
            return uow.workflow_runs.find(complaint_id, number)


class EndWorkflowRun:
    """The work is finished, or the complaint was rejected or cancelled. A run that has ended
    stays as it is."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        run_number: int,
        status: WorkflowExecutionStatus,
        *,
        fence: Fence | None = None,
    ) -> None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            uow.lifecycle.get(complaint_id, lock=True)
            if fence is not None:
                uow.leases.check(fence)
            run = uow.workflow_runs.find(complaint_id, run_number)
            if run is None or run.execution_status not in _OPEN:
                return
            uow.workflow_runs.finish(run.id, status)
            uow.commit()
