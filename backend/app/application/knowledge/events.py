"""The event that makes a worker check a file (Doc 08 §13)."""

from datetime import timedelta
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.common.types import ActionSource, ActorType

# How events and the audit log call the records.
DOCUMENT = "knowledge_document"
VERSION = "knowledge_doc_version"
JOB = "ingestion_job"

CHECK_DOCUMENT_EVENT = "KnowledgeCheckRequested"


def ask_for_check(uow: UnitOfWork, job_id: UUID, *, delay: timedelta = timedelta(0)) -> None:
    uow.outbox.add(
        event_type=CHECK_DOCUMENT_EVENT,
        aggregate_type=JOB,
        aggregate_id=job_id,
        payload={"job_id": str(job_id)},
        delay=delay,
    )


def knowledge_worker(organization_id: UUID) -> ActorContext:
    """Without any permission: it only keeps the records of the check itself."""
    return ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.WORKER
    )
