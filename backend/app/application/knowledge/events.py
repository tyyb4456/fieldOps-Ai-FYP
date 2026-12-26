"""The events that make a worker check or prepare a file (Doc 08 §13)."""

from datetime import timedelta
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.common.types import ActionSource, ActorType
from app.domain.knowledge.documents import JobKind

# How events and the audit log call the records.
DOCUMENT = "knowledge_document"
VERSION = "knowledge_doc_version"
JOB = "ingestion_job"

CHECK_DOCUMENT_EVENT = "KnowledgeCheckRequested"
PREPARE_DOCUMENT_EVENT = "KnowledgePreparationRequested"

_EVENTS = {
    JobKind.CHECK: CHECK_DOCUMENT_EVENT,
    JobKind.PREPARE: PREPARE_DOCUMENT_EVENT,
}


def ask_for(
    uow: UnitOfWork, job_id: UUID, kind: JobKind, *, delay: timedelta = timedelta(0)
) -> None:
    uow.outbox.add(
        event_type=_EVENTS[kind],
        aggregate_type=JOB,
        aggregate_id=job_id,
        payload={"job_id": str(job_id)},
        delay=delay,
    )


def add_job(uow: UnitOfWork, version_id: UUID, kind: JobKind) -> UUID:
    """A new job, and the event that starts it."""
    job_id = uow.knowledge.add_job(version_id, kind)
    ask_for(uow, job_id, kind)
    return job_id


def knowledge_worker(organization_id: UUID) -> ActorContext:
    """Without any permission: it only keeps the records of its own job."""
    return ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.WORKER
    )
