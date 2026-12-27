"""The dispatcher of the proof, as its own process.

    python -m tests.integration.proof.dispatcher

It sends the lifecycle events and the emails of one organization (``PROOF_ORGANIZATION``) to
the worker app's queues, every 0.1 seconds. With ``PROOF_FAULT=exit_after_publish:<event type>``
it ends once right after it has given an event of that type to Redis, before it marks the event
as sent.
"""

import os
import time
from uuid import UUID

from app.application.notifications.email_events import EMAIL_EVENT
from app.infrastructure.outbox.dispatcher import EventHandler, OutboxDispatcher, SavedEvent
from app.workers.publisher import celery_handlers
from app.workers.workflow import LIFECYCLE_EVENTS
from tests.integration.proof.faults import DISPATCHER_EXIT_CODE, fire_once
from tests.integration.proof.worker_app import _session_factory, app


def _handlers() -> dict[str, EventHandler]:
    handlers = {
        event_type: handler
        for event_type, handler in celery_handlers(app).items()
        if event_type in LIFECYCLE_EVENTS or event_type == EMAIL_EVENT
    }
    fault = os.environ.get("PROOF_FAULT", "")
    if fault.startswith("exit_after_publish:"):
        event_type = fault.split(":", 1)[1]
        publish = handlers[event_type]

        def publish_and_die(event: SavedEvent) -> None:
            publish(event)
            if fire_once():
                os._exit(DISPATCHER_EXIT_CODE)

        handlers[event_type] = publish_and_die
    return handlers


def main() -> None:
    dispatcher = OutboxDispatcher(
        _session_factory(), _handlers(), UUID(os.environ["PROOF_ORGANIZATION"])
    )
    print("dispatcher ready", flush=True)
    while True:
        counts = dispatcher.run_once()
        if not (counts.dispatched or counts.to_retry or counts.failed):
            time.sleep(0.1)


if __name__ == "__main__":
    main()
