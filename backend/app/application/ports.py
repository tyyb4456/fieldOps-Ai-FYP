"""What use cases need from the infrastructure (Doc 02 §2.8).

The application layer defines these interfaces and never imports SQLAlchemy. Repository ports
are next to the use cases that need them.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from app.application.complaints.ports import ComplaintLifecycleRepository
from app.application.completion_reports.ports import CompletionReportRepository
from app.application.context import ActorContext
from app.application.conversations.action_ports import PreparedActionRepository
from app.application.conversations.ports import ConversationRepository
from app.application.conversations.run_ports import RunRepository
from app.application.evidence.ports import EvidenceRepository
from app.application.imports.ports import ImportRepository
from app.application.information_requests.ports import InformationRequestRepository
from app.application.investigations.ports import ArtifactRepository
from app.application.invitations.views import InvitationViews
from app.application.knowledge.registry import KnowledgeRepository
from app.application.limits import Limits
from app.application.notifications.email_ports import EmailRepository
from app.application.notifications.ports import NotificationRepository
from app.application.operations.ports import OperationalQueries
from app.application.organizations.ports import (
    InvitationRepository,
    MemberRepository,
    OrganizationSetup,
)
from app.application.reviews.ports import ReviewRepository
from app.application.setup.ports import (
    PeopleRepository,
    SetupRepository,
    TechnicianRepository,
)
from app.application.setup.views import SetupViews
from app.application.work_orders.ports import WorkRepository
from app.application.workflow_runs.ports import WorkflowLeases, WorkflowRunRepository
from app.common.types import AuditOutcome

# Event payloads hold references, not records (Doc 08 §7), so values are scalars.
EventPayload = Mapping[str, str | int | bool | None]


class Outbox(Protocol):
    def add(
        self,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: UUID,
        payload: EventPayload,
        delay: timedelta = timedelta(0),
    ) -> UUID:
        """Record an event in the current transaction and return its ID.

        With a ``delay`` nobody handles it before that time has passed.
        """
        ...


class EventReceipts(Protocol):
    """An event can reach a worker twice. Its receipt is saved together with the work."""

    def has(self, event_id: UUID, consumer: str) -> bool: ...

    def add(self, event_id: UUID, consumer: str) -> bool:
        """False when somebody else was faster. Do nothing for this event then."""
        ...


class AuditLog(Protocol):
    def record(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: UUID | None,
        outcome: AuditOutcome = AuditOutcome.SUCCEEDED,
        reason: str | None = None,
        code: str | None = None,
        changes: Mapping[str, object] | None = None,
    ) -> None:
        """Record who did what. Actor, organization, and request ID come from the context.

        ``reason`` is what a person has typed. It is saved beside the entry, because nobody can
        delete an entry for 36 months (ADR 0016). ``code`` is one of our own, and a part of the
        entry. ``changes`` never holds words or names of people.
        """
        ...


class Restores(Protocol):
    """Whether the database was just brought back from a backup (ADR 0016)."""

    def is_open(self) -> bool:
        """Then what waits to be sent may have been sent long ago, and nobody sends it by itself.
        ``restore finish`` ends it."""
        ...


@dataclass(frozen=True, slots=True)
class StoredResult:
    resource_id: UUID | None
    result: Mapping[str, object]


class IdempotencyStore(Protocol):
    def begin(
        self, *, operation: str, key: str, request: Mapping[str, object]
    ) -> StoredResult | None:
        """Claim the key. Returns the earlier result if this request already succeeded.

        Raises ``IdempotencyKeyReusedError`` when the key was used with other input.
        """
        ...

    def complete(
        self,
        *,
        operation: str,
        key: str,
        resource_id: UUID | None,
        result: Mapping[str, object],
    ) -> None:
        """Store the result in the same transaction as the business change."""
        ...


class UnitOfWork(Protocol):
    """One short transaction, bound to one organization.

    Leaving the block without ``commit()`` rolls everything back. Never call a
    model, a broker, or another external service inside it (Doc 02 §2.17).
    """

    @property
    def limits(self) -> Limits: ...
    @property
    def outbox(self) -> Outbox: ...
    @property
    def receipts(self) -> EventReceipts: ...
    @property
    def restores(self) -> Restores: ...
    @property
    def audit(self) -> AuditLog: ...
    @property
    def idempotency(self) -> IdempotencyStore: ...
    @property
    def members(self) -> MemberRepository: ...
    @property
    def invitations(self) -> InvitationRepository: ...
    @property
    def invitation_views(self) -> InvitationViews: ...
    @property
    def organization_setup(self) -> OrganizationSetup: ...
    @property
    def setup(self) -> SetupRepository: ...
    @property
    def setup_views(self) -> SetupViews: ...
    @property
    def imports(self) -> ImportRepository: ...
    @property
    def people(self) -> PeopleRepository: ...
    @property
    def technicians(self) -> TechnicianRepository: ...
    @property
    def lifecycle(self) -> ComplaintLifecycleRepository: ...
    @property
    def work(self) -> WorkRepository: ...
    @property
    def reviews(self) -> ReviewRepository: ...
    @property
    def information_requests(self) -> InformationRequestRepository: ...
    @property
    def workflow_runs(self) -> WorkflowRunRepository: ...
    @property
    def leases(self) -> WorkflowLeases: ...
    @property
    def completion_reports(self) -> CompletionReportRepository: ...
    @property
    def evidence(self) -> EvidenceRepository: ...
    @property
    def conversations(self) -> ConversationRepository: ...
    @property
    def runs(self) -> RunRepository: ...
    @property
    def prepared_actions(self) -> PreparedActionRepository: ...
    @property
    def artifacts(self) -> ArtifactRepository: ...
    @property
    def knowledge(self) -> KnowledgeRepository: ...
    @property
    def notifications(self) -> NotificationRepository: ...
    @property
    def emails(self) -> EmailRepository: ...
    @property
    def operations(self) -> OperationalQueries: ...

    def commit(self) -> None: ...

    def __enter__(self) -> Self: ...
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...


UnitOfWorkFactory = Callable[[ActorContext], UnitOfWork]
