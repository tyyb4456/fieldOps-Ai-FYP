"""The event that makes a worker send one email (ADR 0011 decision 30, ADR 0015 decision 11)."""

from datetime import timedelta
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.common.types import ActionSource, ActorType

# How events and the audit log call the record.
EMAIL = "notification_email"
EMAIL_EVENT = "EmailRequested"


def ask_for_email(
    uow: UnitOfWork, email_id: UUID, *, attempt: int = 1, delay: timedelta = timedelta(0)
) -> None:
    uow.outbox.add(
        event_type=EMAIL_EVENT,
        aggregate_type=EMAIL,
        aggregate_id=email_id,
        payload={"email_id": str(email_id), "attempt": attempt},
        delay=delay,
    )


def email_worker(organization_id: UUID) -> ActorContext:
    """Without any permission: it can only do what the use cases of emails do by themselves."""
    return ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.WORKER
    )
