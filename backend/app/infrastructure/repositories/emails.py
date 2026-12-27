"""The delivery of emails. Only workers and admins use it, never a person for themselves."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, tuple_, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.notifications.email_events import EMAIL
from app.application.notifications.email_ports import (
    ComplaintForEmail,
    EmailContext,
    EmailRecord,
    EmailRef,
    FailedEmail,
)
from app.application.paging import Page
from app.common.types import OutboxStatus
from app.domain.approvals.enums import ApprovalStatus
from app.domain.complaints.enums import Severity
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.notifications.emails import EmailFacts
from app.domain.notifications.enums import EmailSkip, EmailStatus
from app.domain.organizations.enums import (
    MembershipStatus,
    OrganizationStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    ApprovalRequest,
    Complaint,
    CustomerAccountMember,
    InformationRequest,
    Notification,
    NotificationEmail,
    Organization,
    OrganizationMember,
    OutboxEvent,
    TechnicianAssignment,
    TechnicianProfile,
    User,
    WorkOrder,
)
from app.infrastructure.repositories.base import TenantRepository

_FREE = {"claimed_by": None, "claimed_until": None}


class SqlEmailRepository:
    """Implements ``app.application.notifications.email_ports.EmailRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id
        self._rows = TenantRepository(NotificationEmail, session, organization_id)

    def about(self, complaint_id: UUID) -> ComplaintForEmail:
        # Not through the visibility rule: whoever makes the change need not see the complaint.
        reporter, severity = self._session.execute(
            select(Complaint.created_by_user_id, Complaint.severity).where(
                Complaint.organization_id == self._organization_id, Complaint.id == complaint_id
            )
        ).one()
        return ComplaintForEmail(
            reported_by_user_id=reporter, safety_risk=severity is Severity.SAFETY_RISK
        )

    def add(self, notification_id: UUID) -> UUID:
        return self._rows.add(NotificationEmail(notification_id=notification_id)).id

    def lock(self, email_id: UUID) -> EmailRecord:
        row = self._rows.get(email_id, for_update=True)
        return EmailRecord(
            id=row.id,
            status=row.status,
            reason=row.reason,
            send_number=row.send_number,
            requested_at=row.requested_at,
            unclear_since=row.unclear_since,
            claimed_by=row.claimed_by,
            claimed_until=row.claimed_until,
        )

    # --- Before sending -------------------------------------------------------------------

    def context(self, email_id: UUID) -> EmailContext:
        notification, user, complaint, organization, work_order_reference = self._session.execute(
            select(Notification, User, Complaint, Organization, WorkOrder.reference)
            .join(NotificationEmail, NotificationEmail.notification_id == Notification.id)
            .join(User, User.id == Notification.recipient_user_id)
            .join(Complaint, Complaint.id == Notification.complaint_id)
            .join(Organization, Organization.id == Notification.organization_id)
            .outerjoin(WorkOrder, WorkOrder.id == Notification.work_order_id)
            .where(
                Notification.organization_id == self._organization_id,
                NotificationEmail.id == email_id,
            )
            # What it was a moment ago does not count.
            .execution_options(populate_existing=True)
        ).one()
        question = self._session.execute(
            select(InformationRequest.status, InformationRequest.due_at).where(
                InformationRequest.organization_id == self._organization_id,
                InformationRequest.id == notification.source_id,
            )
        ).one_or_none()
        question_status: InformationRequestStatus | None = None
        due_at: datetime | None = None
        if question is not None:
            question_status, due_at = question
        for_technician = notification.role is Role.TECHNICIAN
        current = self._current_assignment(notification) if for_technician else None
        has_the_job = current in (AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE)
        return EmailContext(
            facts=EmailFacts(
                type=notification.type,
                has_access=user.status is UserStatus.ACTIVE
                and organization.status is OrganizationStatus.ACTIVE
                and self._has_role(notification, complaint.customer_account_id),
                wants_emails=user.emails_enabled,
                complaint_status=complaint.status,
                question_status=question_status,
                due_at=due_at,
                assignment_status=self._assignment_status(notification.source_id),
                review_status=self._review_status(notification.approval_request_id),
                current_assignment=current,
            ),
            address=user.email,
            role=notification.role,
            reference=(for_technician and work_order_reference) or complaint.reference,
            complaint_id=notification.complaint_id,
            work_order_id=notification.work_order_id if has_the_job else None,
            review_id=notification.approval_request_id,
            time_zone=organization.time_zone,
        )

    def _has_role(self, notification: Notification, account_id: UUID) -> bool:
        if notification.role is Role.CUSTOMER:
            member: ColumnElement[bool] = exists().where(
                CustomerAccountMember.organization_id == self._organization_id,
                CustomerAccountMember.customer_account_id == account_id,
                CustomerAccountMember.user_id == notification.recipient_user_id,
                CustomerAccountMember.status == MembershipStatus.ACTIVE,
            )
        else:
            member = exists().where(
                OrganizationMember.organization_id == self._organization_id,
                OrganizationMember.user_id == notification.recipient_user_id,
                OrganizationMember.role == StaffRole(notification.role.value),
                OrganizationMember.status == MembershipStatus.ACTIVE,
            )
        return bool(self._session.scalar(select(member)))

    def _current_assignment(self, notification: Notification) -> AssignmentStatus | None:
        """The open one of this person for this job. There is at most one."""
        return self._session.scalar(
            select(TechnicianAssignment.status)
            .join(
                TechnicianProfile,
                TechnicianProfile.id == TechnicianAssignment.technician_profile_id,
            )
            .where(
                TechnicianAssignment.organization_id == self._organization_id,
                TechnicianAssignment.work_order_id == notification.work_order_id,
                TechnicianAssignment.status.in_(
                    (AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE)
                ),
                TechnicianProfile.organization_id == self._organization_id,
                TechnicianProfile.user_id == notification.recipient_user_id,
            )
        )

    def _assignment_status(self, assignment_id: UUID) -> AssignmentStatus | None:
        return self._session.scalar(
            select(TechnicianAssignment.status).where(
                TechnicianAssignment.organization_id == self._organization_id,
                TechnicianAssignment.id == assignment_id,
            )
        )

    def _review_status(self, review_id: UUID | None) -> ApprovalStatus | None:
        if review_id is None:
            return None
        return self._session.scalar(
            select(ApprovalRequest.status).where(
                ApprovalRequest.organization_id == self._organization_id,
                ApprovalRequest.id == review_id,
            )
        )

    # --- Results --------------------------------------------------------------------------

    def _change(self, email_id: UUID, **values: object) -> None:
        self._session.execute(
            update(NotificationEmail)
            .where(
                NotificationEmail.organization_id == self._organization_id,
                NotificationEmail.id == email_id,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    def start_sending(self, email_id: UUID, *, claim: str, now: datetime, until: datetime) -> None:
        self._change(
            email_id,
            claimed_by=claim,
            claimed_until=until,
            unclear_since=func.coalesce(NotificationEmail.unclear_since, now),
        )

    def stop_sending(self, email_id: UUID, *, unclear_since: datetime | None) -> None:
        self._change(email_id, unclear_since=unclear_since, **_FREE)

    def mark_sent(self, email_id: UUID, *, provider_id: str | None) -> None:
        self._change(
            email_id,
            status=EmailStatus.SENT,
            reason=None,
            unclear_since=None,
            provider_message_id=provider_id,
            sent_at=func.now(),
            **_FREE,
        )

    def mark_failed(
        self, email_id: UUID, *, error_class: str, unclear_since: datetime | None
    ) -> None:
        self._change(
            email_id,
            status=EmailStatus.FAILED,
            reason=error_class,
            unclear_since=unclear_since,
            **_FREE,
        )

    def mark_skipped(self, email_id: UUID, reason: EmailSkip) -> None:
        self._change(email_id, status=EmailStatus.SKIPPED, reason=reason.value, **_FREE)

    def ask_again(self, email_id: UUID, *, new_key: bool) -> None:
        values: dict[str, object] = {
            "status": EmailStatus.PENDING,
            "reason": None,
            "requested_at": func.now(),
        }
        if new_key:
            values |= {"send_number": NotificationEmail.send_number + 1, "unclear_since": None}
        self._change(email_id, **values, **_FREE)

    # --- For admins -----------------------------------------------------------------------

    def failed(self, page: Page) -> Sequence[FailedEmail]:
        order = (NotificationEmail.updated_at, NotificationEmail.id)
        statement = (
            select(NotificationEmail, Notification, User.display_name, Complaint.reference)
            .join(Notification, Notification.id == NotificationEmail.notification_id)
            .join(User, User.id == Notification.recipient_user_id)
            .join(Complaint, Complaint.id == Notification.complaint_id)
            .where(
                NotificationEmail.organization_id == self._organization_id,
                Notification.organization_id == self._organization_id,
                Complaint.organization_id == self._organization_id,
                NotificationEmail.status == EmailStatus.FAILED,
            )
        )
        if page.after_id is not None:
            position = (
                select(*order)
                .where(
                    NotificationEmail.organization_id == self._organization_id,
                    NotificationEmail.id == page.after_id,
                )
                .correlate(None)
                .scalar_subquery()
            )
            statement = statement.where(tuple_(*order) < position)
        rows = self._session.execute(
            statement.order_by(*(column.desc() for column in order)).limit(page.limit)
        )
        return [
            FailedEmail(
                id=email.id,
                type=notification.type,
                recipient_name=name,
                recipient_role=notification.role,
                complaint_id=notification.complaint_id,
                complaint_reference=reference,
                failed_at=email.updated_at,
                error_class=email.reason,
                may_have_arrived=email.unclear_since is not None,
            )
            for email, notification, name, reference in rows
        ]

    def failed_count(self) -> int:
        return (
            self._session.scalar(
                select(func.count()).where(
                    NotificationEmail.organization_id == self._organization_id,
                    NotificationEmail.status == EmailStatus.FAILED,
                )
            )
            or 0
        )


class SqlEmailDirectory:
    """Implements ``app.application.notifications.email_ports.EmailDirectory``."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def forgotten(self, *, before: datetime, limit: int) -> Sequence[EmailRef]:
        has_event = exists().where(
            OutboxEvent.organization_id == NotificationEmail.organization_id,
            OutboxEvent.aggregate_type == EMAIL,
            OutboxEvent.aggregate_id == NotificationEmail.id,
            # Its task can still be waiting for a free worker.
            or_(
                OutboxEvent.status == OutboxStatus.PENDING,
                and_(
                    OutboxEvent.status == OutboxStatus.DISPATCHED,
                    OutboxEvent.dispatched_at > before,
                ),
            ),
        )
        statement = (
            select(NotificationEmail.id, NotificationEmail.organization_id)
            .where(
                NotificationEmail.status == EmailStatus.PENDING,
                NotificationEmail.updated_at < before,
                or_(
                    NotificationEmail.claimed_until.is_(None),
                    NotificationEmail.claimed_until < before,
                ),
                ~has_event,
            )
            .order_by(NotificationEmail.updated_at, NotificationEmail.id)
            .limit(limit)
        )
        try:
            with self._session_factory() as session:
                rows = session.execute(statement).all()
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise
        return [EmailRef(id=id_, organization_id=organization_id) for id_, organization_id in rows]
