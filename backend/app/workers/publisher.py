"""Gives saved events to Celery."""

from collections.abc import Callable, Collection
from datetime import timedelta
from functools import partial

from celery import Celery
from kombu.exceptions import OperationalError

from app.common.exceptions import PostponedError
from app.infrastructure.outbox.dispatcher import EventHandler, SavedEvent
from app.workers.jobs import EVENT_JOBS, Envelope, EventJob, Queue
from app.workers.workflow import LIFECYCLE_EVENTS, WORKFLOW_TASK, WorkflowEnvelope

# The workflow's worker handles them, also for runs of the stand-in (ADR 0011, decision 4).
WORKFLOW_EVENTS: frozenset[str] = LIFECYCLE_EVENTS

BROKER_WAIT = timedelta(seconds=15)

# Saved for whoever needs them later. Today nobody does: notifications are saved together with the
# change itself. They are marked as sent, or they would wait forever and hide the events that
# really hang (ADR 0016). An event that is neither here nor handled fails a test.
WITHOUT_RECEIVER = frozenset(
    {"ApprovalRequested", "CancellationRejected", "ComplaintCompleted", "WorkStarted"}
)


def _nobody(event: SavedEvent) -> None:
    """Nobody waits for this event."""


def celery_handlers(
    app: Celery, workflow_events: Collection[str] = WORKFLOW_EVENTS
) -> dict[str, EventHandler]:
    """By event type. Without a broker the event stays in the database, for as long as it takes.

    ``workflow_events`` go to the workflow on its own queue.
    """

    def send(name: str, queue: Queue, message: dict[str, object], event: SavedEvent) -> None:
        try:
            app.send_task(
                name,
                args=[message],
                queue=queue.value,
                # Makes it possible to follow an event through the logs.
                task_id=str(event.id),
                retry=False,
            )
        except (OperationalError, OSError):
            raise PostponedError(BROKER_WAIT) from None

    def publish(job: EventJob, event: SavedEvent) -> None:
        send(job.name, job.queue, Envelope.of(event).to_message(), event)

    def to_workflow(event: SavedEvent) -> None:
        send(WORKFLOW_TASK, Queue.WORKFLOW, WorkflowEnvelope.of(event).to_message(), event)

    both = set(EVENT_JOBS) & set(workflow_events)
    if both:
        raise ValueError(f"an event has one consumer, not two: {sorted(both)}")
    handlers: dict[str, Callable[[SavedEvent], None]] = {
        event_type: partial(publish, job) for event_type, job in EVENT_JOBS.items()
    }
    handlers.update({event_type: to_workflow for event_type in workflow_events})
    handlers.update({event_type: _nobody for event_type in WITHOUT_RECEIVER})
    return handlers
