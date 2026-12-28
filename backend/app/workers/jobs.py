"""What workers do, without any queue.

Celery calls these functions (``tasks.py``). The demo and the browser tests call them directly
(``direct_handlers``), so they run the same code without Redis.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Any, Self
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.api.auth import build_identity_provider
from app.application.conversations.ending import DeleteOldRunEvents
from app.application.evidence.checking import CHECK_FILE_EVENT, CheckFile, ResumeFileChecks
from app.application.evidence.cleanup import DiscardUnusedFiles
from app.application.files import FileStorage
from app.application.identity.ports import IdentityProvider
from app.application.imports.background import (
    ApplyImport,
    ExpireImports,
    PurgeImports,
    ResumeImports,
    ValidateImport,
)
from app.application.imports.events import APPLY_EVENT, CHECK_EVENT
from app.application.invitations.background import (
    ExpireInvitations,
    ResumeInvitations,
    RevokeAtProvider,
    SendRequestedInvitation,
)
from app.application.invitations.events import REVOKE_EVENT, SEND_EVENT
from app.application.invitations.send import SendInvitation
from app.application.knowledge.background import (
    CheckDocument,
    DeleteRejectedDocuments,
    ResumeDocumentChecks,
)
from app.application.knowledge.checks import PdfInspector
from app.application.knowledge.documents import Embedder, TextReader
from app.application.knowledge.events import CHECK_DOCUMENT_EVENT, PREPARE_DOCUMENT_EVENT
from app.application.knowledge.prepare import PrepareDocument
from app.application.notifications.cleanup import DeleteOldNotifications
from app.application.notifications.email_events import EMAIL_EVENT
from app.application.notifications.email_ports import EmailSender
from app.application.notifications.email_sending import AllowedAddresses, ResumeEmails, SendEmail
from app.application.notifications.reminders import SendReminders
from app.application.scanning import VirusScanner
from app.commands.closing import close_unconfirmed
from app.common.types import ActionSource
from app.config import Settings
from app.infrastructure.checkpointing.factory import Checkpoints
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.execution.recovery import Housekeeping
from app.infrastructure.execution.recovery import (
    resend_lost_events as resend_lost_workflow_events,
)
from app.infrastructure.external_services.resend_client import build_email_sender
from app.infrastructure.knowledge.embedders import build_embedder
from app.infrastructure.knowledge.inspector import SubprocessPdfInspector, SubprocessTextReader
from app.infrastructure.outbox.dispatcher import EventHandler, SavedEvent
from app.infrastructure.repositories.emails import SqlEmailDirectory
from app.infrastructure.repositories.evidence import SqlEvidenceDirectory
from app.infrastructure.repositories.identity import SqlIdentityDirectory
from app.infrastructure.repositories.imports import SqlImportDirectory
from app.infrastructure.repositories.information_requests import SqlQuestionDirectory
from app.infrastructure.repositories.knowledge import SqlKnowledgeDirectory
from app.infrastructure.repositories.notifications import SqlNotificationDirectory
from app.infrastructure.repositories.runs import SqlRunDirectory
from app.infrastructure.retention.by_age import DeletionByAge
from app.infrastructure.retention.erasing import Eraser
from app.infrastructure.retention.erasing import finish_erasures as finish_open_erasures
from app.infrastructure.scanners import build_scanner
from app.infrastructure.storage.local import LocalFileStorage, delete_old_folders
from app.workers.workflow import LIFECYCLE_EVENTS

# 2: ``record_id`` instead of ``invitation_id``, because imports have events too.
ENVELOPE_VERSION = 2

# Limits of every task (Doc 08 §12.1). The sweep waits at least the hard one.
SOFT_LIMIT_S = 540
HARD_LIMIT_S = 600


class Queue(StrEnum):
    # Everything that has no queue of its own, also the regular housekeeping.
    GENERAL = "general"
    # Talks to other services, so it mostly waits.
    NOTIFICATIONS = "notifications"
    # Runs of the lifecycle graph (Doc 08 §8). Its own workers, so a long import never holds
    # up a decision.
    WORKFLOW = "workflow"
    # Opens documents of strangers (Doc 08 §13). It needs time and memory.
    INGESTION = "ingestion"


def sign_task(queue: Queue) -> str:
    """Beat sends it every minute, and a worker that runs it is alive (ADR 0016)."""
    return f"{queue}.give_sign"


# What a worker without ``-Q`` listens to. The others get workers of their own.
DEFAULT_QUEUES = (Queue.GENERAL, Queue.NOTIFICATIONS)


@dataclass(frozen=True, slots=True)
class Services:
    """What the jobs need. One for the whole process."""

    session_factory: sessionmaker[Session]
    provider: IdentityProvider
    redirect_url: str
    expiry_days: int
    # None: EMAIL_SENDER is off.
    email_sender: EmailSender | None
    allowed_addresses: AllowedAddresses
    # For the links in emails.
    frontend_url: str
    storage: FileStorage
    import_expiry_days: int
    import_retention_days: int
    unused_file_hours: int
    scanner: VirusScanner
    inspector: PdfInspector
    reader: TextReader
    embedder: Embedder
    # For the copy of a file that is being checked. On the disk of the storage, because the
    # one of the system can be small.
    work_folder: Path
    # The workflow's own housekeeping. Its checkpoint pool opens only when a checkpoint is
    # deleted.
    housekeeping: Housekeeping
    # What is deleted by its age, when somebody has switched it on.
    old_data: DeletionByAge

    @classmethod
    def build(
        cls,
        settings: Settings,
        *,
        session_factory: sessionmaker[Session] | None = None,
        provider: IdentityProvider | None = None,
        email_sender: EmailSender | None = None,
    ) -> Self:
        session_factory = session_factory or build_session_factory(build_engine(settings))
        storage = LocalFileStorage(settings.storage_folder)
        return cls(
            session_factory=session_factory,
            provider=provider or build_identity_provider(settings),
            redirect_url=f"{settings.frontend_url.rstrip('/')}/accept-invitation",
            expiry_days=settings.invitation_expiry_days,
            email_sender=email_sender or build_email_sender(settings),
            allowed_addresses=AllowedAddresses.of(
                settings.email_only_to, is_deployed=settings.is_deployed
            ),
            frontend_url=settings.frontend_url,
            storage=storage,
            import_expiry_days=settings.import_expiry_days,
            import_retention_days=settings.import_retention_days,
            unused_file_hours=settings.unused_file_hours,
            scanner=build_scanner(settings),
            inspector=SubprocessPdfInspector(),
            reader=SubprocessTextReader(),
            embedder=build_embedder(settings),
            work_folder=settings.storage_folder / ".work",
            housekeeping=Housekeeping(
                session_factory=session_factory,
                saver=Checkpoints(settings).saver,
                stall_seconds=settings.workflow_stall_seconds,
                recover_limit=settings.workflow_recover_limit,
                hard_limit_seconds=HARD_LIMIT_S,
                retention_days=settings.checkpoint_retention_days,
            ),
            old_data=DeletionByAge(
                session_factory=session_factory,
                storage=storage,
                storage_folder=settings.storage_folder,
                content_months=settings.content_retention_months,
                workflow_events=LIFECYCLE_EVENTS,
            ),
        )

    def send_invitation(self, source: ActionSource) -> SendInvitation:
        return SendInvitation(
            SqlIdentityDirectory(self.session_factory),
            self.provider,
            unit_of_work_factory(self.session_factory),
            redirect_url=self.redirect_url,
            expiry_days=self.expiry_days,
            source=source,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Envelope:
    """The message of one event: only IDs. The job loads the record itself, and checks that it
    belongs to this organization."""

    event_id: UUID
    organization_id: UUID
    # An invitation, an email, an import, a file, or a job for a document. The job knows which.
    record_id: UUID
    attempt: int
    # Of the request that this work goes back to. Only for the log, the audit and later events.
    correlation_id: str | None = None

    @classmethod
    def of(cls, event: SavedEvent) -> Self:
        return cls(
            event_id=event.id,
            organization_id=event.organization_id,
            record_id=event.aggregate_id,
            attempt=int(event.payload.get("attempt", 1)),
            correlation_id=event.correlation_id,
        )

    def to_message(self) -> dict[str, Any]:
        return {
            "version": ENVELOPE_VERSION,
            "event_id": str(self.event_id),
            "organization_id": str(self.organization_id),
            "record_id": str(self.record_id),
            "attempt": self.attempt,
            "correlation_id": self.correlation_id,
        }

    @classmethod
    def from_message(cls, message: Mapping[str, Any]) -> Self:
        if message["version"] != ENVELOPE_VERSION:
            raise ValueError("this worker does not know this version of the message")
        return cls(
            event_id=UUID(message["event_id"]),
            organization_id=UUID(message["organization_id"]),
            record_id=UUID(message["record_id"]),
            attempt=int(message["attempt"]),
            correlation_id=message.get("correlation_id"),
        )


# --- For one event ------------------------------------------------------------------------


def send_invitation(services: Services, envelope: Envelope) -> None:
    SendRequestedInvitation(
        SqlIdentityDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
        services.send_invitation(ActionSource.WORKER),
    ).execute(
        envelope.event_id,
        envelope.organization_id,
        envelope.record_id,
        attempt=envelope.attempt,
    )


def revoke_clerk_invitation(services: Services, envelope: Envelope) -> None:
    RevokeAtProvider(
        SqlIdentityDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
        services.provider,
    ).execute(
        envelope.event_id,
        envelope.organization_id,
        envelope.record_id,
        attempt=envelope.attempt,
    )


def send_email(services: Services, envelope: Envelope) -> None:
    SendEmail(
        unit_of_work_factory(services.session_factory),
        services.email_sender,
        services.allowed_addresses,
        frontend_url=services.frontend_url,
    ).execute(
        envelope.event_id,
        envelope.organization_id,
        envelope.record_id,
        attempt=envelope.attempt,
    )


def validate_import(services: Services, envelope: Envelope) -> None:
    ValidateImport(
        unit_of_work_factory(services.session_factory),
        services.storage,
        expiry_days=services.import_expiry_days,
    ).execute(envelope.event_id, envelope.organization_id, envelope.record_id)


def commit_import(services: Services, envelope: Envelope) -> None:
    ApplyImport(
        unit_of_work_factory(services.session_factory),
        SqlIdentityDirectory(services.session_factory),
    ).execute(envelope.event_id, envelope.organization_id, envelope.record_id)


def check_document(services: Services, envelope: Envelope) -> None:
    CheckDocument(
        unit_of_work_factory(services.session_factory),
        services.storage,
        services.scanner,
        services.inspector,
        work_folder=services.work_folder,
    ).execute(envelope.event_id, envelope.organization_id, envelope.record_id)


def check_file(services: Services, envelope: Envelope) -> None:
    CheckFile(
        unit_of_work_factory(services.session_factory),
        services.storage,
        services.scanner,
        work_folder=services.work_folder,
    ).execute(envelope.event_id, envelope.organization_id, envelope.record_id)


def prepare_document(services: Services, envelope: Envelope) -> None:
    # Large, and only the worker of this queue needs it.
    from app.infrastructure.knowledge.splitting import split_document

    PrepareDocument(
        unit_of_work_factory(services.session_factory),
        services.storage,
        services.reader,
        split_document,
        services.embedder,
        work_folder=services.work_folder,
    ).execute(envelope.event_id, envelope.organization_id, envelope.record_id)


@dataclass(frozen=True, slots=True)
class EventJob:
    run: Callable[[Services, Envelope], None]
    queue: Queue

    @property
    def name(self) -> str:
        """Of the Celery task."""
        return f"{self.queue}.{self.run.__name__}"


EVENT_JOBS: Mapping[str, EventJob] = {
    SEND_EVENT: EventJob(send_invitation, Queue.NOTIFICATIONS),
    REVOKE_EVENT: EventJob(revoke_clerk_invitation, Queue.NOTIFICATIONS),
    EMAIL_EVENT: EventJob(send_email, Queue.NOTIFICATIONS),
    CHECK_EVENT: EventJob(validate_import, Queue.GENERAL),
    APPLY_EVENT: EventJob(commit_import, Queue.GENERAL),
    CHECK_DOCUMENT_EVENT: EventJob(check_document, Queue.INGESTION),
    CHECK_FILE_EVENT: EventJob(check_file, Queue.INGESTION),
    PREPARE_DOCUMENT_EVENT: EventJob(prepare_document, Queue.INGESTION),
}


# --- Regularly ----------------------------------------------------------------------------


def close_unconfirmed_complaints(services: Services) -> None:
    close_unconfirmed(services.session_factory, source=ActionSource.WORKER)


def expire_invitations(services: Services) -> None:
    ExpireInvitations(
        SqlIdentityDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def resume_invitations(services: Services) -> None:
    ResumeInvitations(
        SqlIdentityDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def expire_imports(services: Services) -> None:
    ExpireImports(
        SqlImportDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def resume_imports(services: Services) -> None:
    ResumeImports(
        SqlImportDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def purge_import_data(services: Services) -> None:
    PurgeImports(
        SqlImportDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
        services.storage,
        retention_days=services.import_retention_days,
    ).execute()


def discard_unused_files(services: Services) -> None:
    DiscardUnusedFiles(
        SqlEvidenceDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
        services.storage,
        unused_hours=services.unused_file_hours,
    ).execute()


def resume_file_checks(services: Services) -> None:
    ResumeFileChecks(
        SqlEvidenceDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def resume_document_checks(services: Services) -> None:
    ResumeDocumentChecks(
        SqlKnowledgeDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def delete_rejected_documents(services: Services) -> None:
    DeleteRejectedDocuments(
        SqlKnowledgeDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
        services.storage,
    ).execute()
    delete_old_folders(services.work_folder)


def delete_old_run_events(services: Services) -> None:
    DeleteOldRunEvents(
        SqlRunDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def delete_old_notifications(services: Services) -> None:
    DeleteOldNotifications(
        SqlNotificationDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def send_information_request_reminders(services: Services) -> None:
    SendReminders(
        SqlQuestionDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def resume_emails(services: Services) -> None:
    ResumeEmails(
        SqlEmailDirectory(services.session_factory),
        unit_of_work_factory(services.session_factory),
    ).execute()


def reconcile_workflows(services: Services) -> None:
    services.housekeeping.reconcile()


def resend_lost_events(services: Services) -> None:
    resend_lost_workflow_events(services.session_factory, LIFECYCLE_EVENTS)


def sweep_stalled_workflows(services: Services) -> None:
    services.housekeeping.sweep()


def delete_old_checkpoints(services: Services) -> None:
    services.housekeeping.delete_checkpoints()


def finish_erasures(services: Services) -> None:
    """What somebody has asked for, and the part at Clerk (ADR 0016)."""
    finish_open_erasures(
        Eraser(services.session_factory, services.storage, ActionSource.WORKER), services.provider
    )


def delete_old_data(services: Services) -> None:
    """At first it only counts (ADR 0016)."""
    services.old_data.run()


@dataclass(frozen=True, slots=True)
class RegularJob:
    """Repeating it does no harm: each looks for records that still need it."""

    run: Callable[[Services], None]
    # Minutes of the hour, as in crontab.
    minutes: str
    # A worker that was away does not need to catch up.
    expires_s: int
    # It can make emails. After a restore it would do what was done in the lost hours, so
    # ``restore finish`` runs it first (ADR 0016).
    tells_people: bool = False

    @property
    def name(self) -> str:
        return f"{Queue.GENERAL}.{self.run.__name__}"

    @property
    def late_after(self) -> timedelta:
        """Three runs in a row were missed, or did not work. ``minutes`` has one of three forms:
        every minute, every so many minutes, or once in an hour."""
        if self.minutes == "*":
            return timedelta(minutes=5)
        if self.minutes.startswith("*/"):
            return 3 * timedelta(minutes=int(self.minutes.removeprefix("*/")))
        return 3 * timedelta(hours=1)


REGULAR_JOBS = (
    RegularJob(close_unconfirmed_complaints, "5", 3000, tells_people=True),
    RegularJob(expire_invitations, "20", 3000),
    RegularJob(resume_invitations, "*/10", 500),
    RegularJob(expire_imports, "35", 3000),
    RegularJob(resume_imports, "*/10", 500),
    RegularJob(purge_import_data, "50", 3000),
    RegularJob(discard_unused_files, "40", 3000),
    RegularJob(resume_file_checks, "*/10", 500),
    RegularJob(resume_document_checks, "*/10", 500),
    RegularJob(delete_rejected_documents, "55", 3000),
    RegularJob(delete_old_run_events, "25", 3000),
    RegularJob(delete_old_notifications, "45", 3000),
    RegularJob(send_information_request_reminders, "10", 3000, tells_people=True),
    RegularJob(resume_emails, "*/10", 500),
    # The workflow (Doc 08 §15, ADR 0011 recommendations 14 and 16).
    RegularJob(reconcile_workflows, "*", 50),
    RegularJob(sweep_stalled_workflows, "*/10", 500),
    RegularJob(delete_old_checkpoints, "15", 3000),
    RegularJob(delete_old_data, "30", 3000),
    RegularJob(finish_erasures, "*/10", 500),
    # The other events have jobs of their own, which look for their records (``resume_...``).
    RegularJob(resend_lost_events, "*/10", 500),
)


# --- Without Celery -----------------------------------------------------------------------


def direct_handlers(services: Services) -> dict[str, EventHandler]:
    def handle(job: EventJob, event: SavedEvent) -> None:
        job.run(services, Envelope.of(event))

    return {event_type: partial(handle, job) for event_type, job in EVENT_JOBS.items()}
