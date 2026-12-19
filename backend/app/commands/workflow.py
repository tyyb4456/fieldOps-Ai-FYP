"""The stand-in workflow (ADR 0006, decision 22).

Runs that started before Phase 7, Part B finish on it; new runs use the lifecycle graph
(``app/workflows/lifecycle.py``). Until then it took the steps of the workflow: each event leads
to one use case, called as a workflow actor with only the permissions it needs. An event can
come twice, or too late. The event's ID is the key of the step, so the second time has no
effect, and an event that no longer fits the complaint is done without doing anything.
"""

import logging
from collections.abc import Callable, Mapping
from functools import partial
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWorkFactory
from app.application.work_orders.workflow import (
    CreateWorkOrder,
    FinalizeWorkOrder,
    PrepareAssignmentReview,
    RequestCompletionDetails,
)
from app.application.workflow_runs.actor import workflow_actor
from app.application.workflow_runs.runs import EndWorkflowRun, StartWorkflowRun
from app.common.exceptions import InvalidTransitionError
from app.domain.work_orders.enums import ValidationResult
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.outbox.dispatcher import SavedEvent

logger = logging.getLogger(__name__)

_Step = Callable[[UnitOfWorkFactory, ActorContext, SavedEvent], object]


def _id(event: SavedEvent, name: str) -> UUID:
    return UUID(str(event.payload[name]))


def _create_work_order(uow: UnitOfWorkFactory, actor: ActorContext, event: SavedEvent) -> None:
    CreateWorkOrder(uow).execute(
        actor, _id(event, "complaint_id"), idempotency_key=f"event-{event.id}"
    )


def _prepare_assignment(uow: UnitOfWorkFactory, actor: ActorContext, event: SavedEvent) -> None:
    PrepareAssignmentReview(uow).execute(
        actor, _id(event, "complaint_id"), idempotency_key=f"event-{event.id}"
    )


def _ask_for_details(uow: UnitOfWorkFactory, actor: ActorContext, event: SavedEvent) -> None:
    if event.payload["validation_result"] == ValidationResult.INCOMPLETE:
        RequestCompletionDetails(uow).execute(
            actor, _id(event, "submission_id"), idempotency_key=f"event-{event.id}"
        )


def _finalize(uow: UnitOfWorkFactory, actor: ActorContext, event: SavedEvent) -> None:
    FinalizeWorkOrder(uow).execute(
        actor, _id(event, "work_order_id"), idempotency_key=f"event-{event.id}"
    )


def _start_run(uow: UnitOfWorkFactory, actor: ActorContext, event: SavedEvent) -> None:
    # The first pass has no number in its event.
    number = int(event.payload.get("run_number", 1))
    StartWorkflowRun(uow).execute(actor, _id(event, "complaint_id"), number)


def _end_run(
    status: WorkflowExecutionStatus,
    uow: UnitOfWorkFactory,
    actor: ActorContext,
    event: SavedEvent,
) -> None:
    if (number := event.payload.get("run_number")) is not None:
        EndWorkflowRun(uow).execute(actor, _id(event, "complaint_id"), int(number), status)


_STEPS: Mapping[str, _Step] = {
    "ComplaintCreated": _start_run,
    "ComplaintReopened": _start_run,
    "ComplaintCancelled": partial(_end_run, WorkflowExecutionStatus.CANCELLED),
    "ComplaintRejected": partial(_end_run, WorkflowExecutionStatus.COMPLETED),
    "WorkOrderCompleted": partial(_end_run, WorkflowExecutionStatus.COMPLETED),
    "ComplaintApproved": _create_work_order,
    "WorkOrderCreated": _prepare_assignment,
    "AssignmentRejected": _prepare_assignment,
    "AssignmentReleased": _prepare_assignment,
    "CompletionSubmitted": _ask_for_details,
    "ReportAccepted": _finalize,
}


STAND_IN_EVENTS: frozenset[str] = frozenset(_STEPS)


def run_stand_in(open_unit_of_work: UnitOfWorkFactory, event: SavedEvent) -> None:
    """One step of a run that started on the stand-in. Since Phase 7 the worker calls it, for
    runs whose ``graph_version`` is ``stand-in`` (ADR 0011, decision 4)."""
    step = _STEPS.get(event.event_type)
    if step is None:
        return
    actor = workflow_actor(event.organization_id, request_id=event.correlation_id)
    try:
        step(open_unit_of_work, actor, event)
    except InvalidTransitionError as error:
        # Something else happened first, for example a cancellation. Trying again later
        # would not change that.
        logger.info(
            "outbox event no longer fits",
            extra={
                "event_id": str(event.id),
                "event_type": event.event_type,
                "error": error.code,
            },
        )
