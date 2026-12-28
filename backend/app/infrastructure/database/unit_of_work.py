"""SQLAlchemy unit of work: one session, one transaction, one organization."""

from types import TracebackType
from typing import Self

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.limits import Limits, NoLimits
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.tenancy import scope_session
from app.infrastructure.outbox.writer import SqlOutbox
from app.infrastructure.repositories.artifacts import SqlArtifactRepository
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.complaints import SqlComplaintLifecycleRepository
from app.infrastructure.repositories.completion_reports import SqlCompletionReportRepository
from app.infrastructure.repositories.conversations import SqlConversationRepository
from app.infrastructure.repositories.emails import SqlEmailRepository
from app.infrastructure.repositories.evidence import SqlEvidenceRepository
from app.infrastructure.repositories.identity import (
    SqlInvitationRepository,
    SqlMemberRepository,
    SqlOrganizationSetup,
)
from app.infrastructure.repositories.imports import SqlImportRepository
from app.infrastructure.repositories.information_requests import SqlInformationRequestRepository
from app.infrastructure.repositories.invitation_views import SqlInvitationViews
from app.infrastructure.repositories.knowledge import SqlKnowledgeRepository
from app.infrastructure.repositories.notifications import SqlNotificationRepository
from app.infrastructure.repositories.operational_queries import SqlOperationalQueries
from app.infrastructure.repositories.operations import ComplaintRepository, WorkOrderRepository
from app.infrastructure.repositories.prepared_actions import SqlPreparedActionRepository
from app.infrastructure.repositories.reliability import (
    SqlAuditLog,
    SqlEventReceipts,
    SqlIdempotencyStore,
    SqlRestores,
)
from app.infrastructure.repositories.reviews import SqlReviewRepository
from app.infrastructure.repositories.runs import SqlRunRepository
from app.infrastructure.repositories.setup import SqlPeopleRepository, SqlSetupRepository
from app.infrastructure.repositories.setup_views import SqlSetupViews
from app.infrastructure.repositories.technicians import SqlTechnicianRepository
from app.infrastructure.repositories.work_orders import SqlWorkRepository
from app.infrastructure.repositories.workflow_runs import (
    SqlWorkflowLeases,
    SqlWorkflowRunRepository,
)


class SqlUnitOfWork:
    """Implements ``app.application.ports.UnitOfWork``."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        actor: ActorContext,
        limits: Limits | None = None,
    ) -> None:
        # Only for what a person does. A command or a worker has none.
        self.limits = limits or NoLimits()
        self._session_factory = session_factory
        self._actor = actor
        self._session: Session | None = None

    @property
    def session(self) -> Session:
        if self._session is None:
            raise RuntimeError("use the unit of work inside a 'with' block")
        return self._session

    def __enter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("this unit of work is already open")
        self._session = self._session_factory()
        scope_session(self._session, self._actor.organization_id)
        self.outbox = SqlOutbox(self._session, self._actor)
        self.receipts = SqlEventReceipts(self._session, self._actor.organization_id)
        self.restores = SqlRestores(self._session)
        self.audit = SqlAuditLog(self._session, self._actor)
        self.idempotency = SqlIdempotencyStore(self._session, self._actor)
        self.members = SqlMemberRepository(self._session, self._actor.organization_id)
        self.invitations = SqlInvitationRepository(self._session, self._actor.organization_id)
        self.invitation_views = SqlInvitationViews(self._session, self._actor.organization_id)
        self.organization_setup = SqlOrganizationSetup(self._session, self._actor.organization_id)
        self.setup = SqlSetupRepository(self._session, self._actor.organization_id)
        self.setup_views = SqlSetupViews(self._session, self._actor.organization_id)
        self.imports = SqlImportRepository(self._session, self._actor.organization_id)
        self.knowledge = SqlKnowledgeRepository(self._session, self._actor.organization_id)
        self.people = SqlPeopleRepository(self._session, self._actor.organization_id)
        self.technicians = SqlTechnicianRepository(self._session, self._actor.organization_id)
        self.reviews = SqlReviewRepository(self._session, self._actor)
        self.workflow_runs = SqlWorkflowRunRepository(self._session, self._actor.organization_id)
        self.leases = SqlWorkflowLeases(self._session, self._actor.organization_id)
        self.runs = SqlRunRepository(self._session, self._actor.organization_id)
        self.artifacts = SqlArtifactRepository(self._session, self._actor.organization_id)
        self.prepared_actions = SqlPreparedActionRepository(
            self._session, self._actor.organization_id
        )
        # The rest return only what this actor may see, not the whole organization.
        self.complaints = ComplaintRepository(self._session, self._actor)
        self.work_orders = WorkOrderRepository(self._session, self._actor)
        self.lifecycle = SqlComplaintLifecycleRepository(self._session, self._actor)
        self.work = SqlWorkRepository(self._session, self._actor)
        self.information_requests = SqlInformationRequestRepository(self._session, self._actor)
        self.completion_reports = SqlCompletionReportRepository(
            self._session, self._actor.organization_id
        )
        self.evidence = SqlEvidenceRepository(self._session, self._actor)
        self.conversations = SqlConversationRepository(self._session, self._actor)
        self.notifications = SqlNotificationRepository(self._session, self._actor)
        self.emails = SqlEmailRepository(self._session, self._actor.organization_id)
        self.operations = SqlOperationalQueries(self._session, self._actor)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        session, self._session = self.session, None
        # close() rolls back whatever was not committed. When PostgreSQL has gone away meanwhile,
        # it has done that itself. What was read or committed before is still right.
        try:
            session.close()
        except DBAPIError:
            session.invalidate()
        if exc is not None and (translated := translate_database_error(exc)) is not None:
            raise translated from exc

    def commit(self) -> None:
        self.session.commit()

    def repository[RowT: TenantBase](self, model: type[RowT]) -> TenantRepository[RowT]:
        return TenantRepository(model, self.session, self._actor.organization_id)


def unit_of_work_factory(
    session_factory: sessionmaker[Session], limits: Limits | None = None
) -> UnitOfWorkFactory:
    def open_unit_of_work(actor: ActorContext) -> UnitOfWork:
        return SqlUnitOfWork(session_factory, actor, limits)

    return open_unit_of_work
