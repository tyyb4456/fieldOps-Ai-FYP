"""Writes outbox events in the caller's transaction (Doc 03 §7).

``dispatcher.py`` gives them to their handlers afterwards.
"""

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.application.context import ActorContext
from app.application.ports import EventPayload
from app.infrastructure.database.models import OutboxEvent
from app.infrastructure.observability.context import current_request_id


class SqlOutbox:
    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor

    def add(
        self,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: UUID,
        payload: EventPayload,
        delay: timedelta = timedelta(0),
    ) -> UUID:
        event_id = uuid4()
        self._session.add(
            OutboxEvent(
                id=event_id,
                organization_id=self._actor.organization_id,
                event_type=event_type,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                payload=dict(payload),
                available_at=func.now() + delay,
                due_at=func.now() + delay,
                # A worker has no request of its own, but its task goes back to one.
                correlation_id=self._actor.request_id or current_request_id(),
            )
        )
        return event_id
