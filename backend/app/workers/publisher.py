"""Gives saved events to Celery."""

import logging
from collections.abc import Callable
from datetime import timedelta
from functools import partial

from celery import Celery
from kombu.exceptions import OperationalError

from app.common.exceptions import PostponedError
from app.infrastructure.outbox.dispatcher import EventHandler, SavedEvent
from app.workers.jobs import EVENT_JOBS, Envelope, EventJob

logger = logging.getLogger(__name__)

BROKER_WAIT = timedelta(seconds=15)


def celery_handlers(app: Celery) -> dict[str, EventHandler]:
    """By event type. Without a broker the event stays in the database, for as long as it takes."""

    def publish(job: EventJob, event: SavedEvent) -> None:
        try:
            app.send_task(
                job.name,
                args=[Envelope.of(event).to_message()],
                queue=job.queue.value,
                # Makes it possible to follow an event through the logs.
                task_id=str(event.id),
                retry=False,
            )
        except (OperationalError, OSError):
            raise PostponedError(BROKER_WAIT) from None

    handlers: dict[str, Callable[[SavedEvent], None]] = {
        event_type: partial(publish, job) for event_type, job in EVENT_JOBS.items()
    }
    return handlers
