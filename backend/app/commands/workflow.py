"""The stand-in workflow (ADR 0006, decision 22).

It takes the steps of the AI workflow until Phase 7: each event leads to one use case, called
as a workflow actor with only the permissions it needs. An event can come twice, or too late.
The event's ID is the key of the step, so the second time has no effect, and an event that no
longer fits the complaint is done without doing anything.
"""

import logging
from collections.abc import Callable, Mapping
from functools import partial
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.permissions import WORKFLOW_PERMISSIONS
from app.application.ports import UnitOfWorkFactory
from app.application.work_orders.workflow import (
    CreateWorkOrder,
    FinalizeWorkOrder,
    PrepareAssignmentReview,
    RequestCompletionDetails,
)
from app.application.workflow_runs.runs import EndWorkflowRun, StartWorkflowRun
from app.common.exceptions import InvalidTransitionError
from app.common.types import ActionSource, ActorType
from app.domain.work_orders.enums import ValidationResult
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.outbox.dispatcher import EventHandler, SavedEvent

logger = logging.getLogger(__name__)

_Step = Callable[[UnitOfWorkFactory, ActorContext, SavedEvent], object]


def workflow_actor(organization_id: UUID, *, request_id: str | None = None) -> ActorContext:
    return ActorContext(
        actor_type=ActorType.WORKFLOW,
        organization_id=organization_id,
        source=ActionSource.WORKER,
        permissions=WORKFLOW_PERMISSIONS,
        request_id=request_id,
    )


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


def event_handlers(session_factory: sessionmaker[Session]) -> dict[str, EventHandler]:
    """By event type."""
    open_unit_of_work = unit_of_work_factory(session_factory)

    def handle(step: _Step, event: SavedEvent) -> None:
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

    return {event_type: partial(handle, step) for event_type, step in _STEPS.items()}
