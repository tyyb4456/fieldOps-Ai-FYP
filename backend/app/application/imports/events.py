"""The events that make a worker continue with an import (Doc 08 §13.1)."""

from datetime import timedelta
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.common.types import ActionSource, ActorType

# How events and the audit log call the record.
IMPORT = "import_job"

CHECK_EVENT = "ImportUploaded"
APPLY_EVENT = "ImportConfirmed"


def ask_worker(
    uow: UnitOfWork, event_type: str, import_id: UUID, *, delay: timedelta = timedelta(0)
) -> None:
    uow.outbox.add(
        event_type=event_type,
        aggregate_type=IMPORT,
        aggregate_id=import_id,
        payload={"import_id": str(import_id)},
        delay=delay,
    )


def import_worker(organization_id: UUID) -> ActorContext:
    """Without any permission: it only keeps the records of the import itself."""
    return ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.WORKER
    )
