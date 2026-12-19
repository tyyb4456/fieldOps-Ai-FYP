"""Gives saved events to Celery."""

import logging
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

logger = logging.getLogger(__name__)

BROKER_WAIT = timedelta(seconds=15)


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
    return handlers
