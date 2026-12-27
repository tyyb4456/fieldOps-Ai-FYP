"""Notifications: written for others, read only by their owner."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    ColumnElement,
    ScalarSelect,
    Select,
    and_,
    case,
    delete,
    false,
    func,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.notifications.ports import NewNotification, NotificationRecord, Told
from app.common.exceptions import NotFoundError
from app.domain.notifications.enums import NotificationType
from app.domain.notifications.rules import ROLES
from app.domain.organizations.enums import MembershipStatus, Role, StaffRole, UserStatus
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    Complaint,
    CustomerAccountMember,
    InformationRequest,
    Notification,
    OrganizationMember,
    User,
    WorkOrder,
)
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.operations import assigned_to

_ORDER = (Notification.created_at, Notification.id)


class SqlNotificationRepository:
    """Implements ``app.application.notifications.ports.NotificationRepository``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor
        self._organization_id = actor.organization_id
        self._rows = TenantRepository(Notification, session, actor.organization_id)

    # --- Writing --------------------------------------------------------------------------

    def _recipients(self, role: Role, complaint_id: UUID) -> Select[UUID]:
        """Who has this role now, and can sign in."""
        if role is Role.ADMIN:
            return (
                select(OrganizationMember.user_id)
                .join(User, User.id == OrganizationMember.user_id)
                .where(
                    OrganizationMember.organization_id == self._organization_id,
                    OrganizationMember.role == StaffRole.ADMIN,
                    OrganizationMember.status == MembershipStatus.ACTIVE,
                    User.status == UserStatus.ACTIVE,
                )
            )
        if role is Role.CUSTOMER:
            return (
                select(CustomerAccountMember.user_id)
                .join(User, User.id == CustomerAccountMember.user_id)
                .join(
                    Complaint,
                    and_(
                        Complaint.organization_id == CustomerAccountMember.organization_id,
                        Complaint.customer_account_id == CustomerAccountMember.customer_account_id,
                    ),
                )
                .where(
                    CustomerAccountMember.organization_id == self._organization_id,
                    CustomerAccountMember.status == MembershipStatus.ACTIVE,
                    User.status == UserStatus.ACTIVE,
                    Complaint.id == complaint_id,
                )
            )
        raise ValueError("say which technician it is for")

    def _complaint_of(self, new: NewNotification) -> UUID:
        if new.complaint_id is not None:
            return new.complaint_id
        # Not through the visibility rule: a customer who cancels does not see the job.
        return self._session.scalars(
            select(WorkOrder.complaint_id).where(
                WorkOrder.organization_id == self._organization_id,
                WorkOrder.id == new.work_order_id,
            )
        ).one()

    def add(self, new: NewNotification, *, only_to: UUID | None = None) -> Sequence[Told]:
        role = ROLES[new.type]
        complaint_id = self._complaint_of(new)
        people = (
            {only_to}
            if only_to is not None
            else set(self._session.scalars(self._recipients(role, complaint_id)))
        )
        # Nobody needs to hear of what they did themselves.
        people.discard(self._actor.user_id)
        if not people:
            return []
        told = self._session.execute(
            insert(Notification)
            .values(
                [
                    {
                        "id": uuid4(),
                        "organization_id": self._organization_id,
                        "recipient_user_id": user_id,
                        "role": role,
                        "type": new.type,
                        "source_id": new.source_id,
                        "complaint_id": complaint_id,
                        "work_order_id": new.work_order_id,
                        "approval_request_id": new.review_id,
                    }
                    # Always in the same order, so two changes never wait for each other.
                    for user_id in sorted(people)
                ]
            )
            .on_conflict_do_nothing()
            .returning(Notification.id, Notification.recipient_user_id)
        )
        return [
            Told(id=id_, recipient_user_id=user_id, complaint_id=complaint_id)
            for id_, user_id in told
        ]

    # --- Reading --------------------------------------------------------------------------

    def _own(self) -> ColumnElement[bool]:
        """Theirs, in a role that they still have. Who left a customer account no longer sees
        what was said about it."""
        accounts = select(Complaint.id).where(
            Complaint.organization_id == self._organization_id,
            Complaint.customer_account_id.in_(self._actor.account_ids),
        )
        in_role: list[ColumnElement[bool]] = [false()]
        for role in self._actor.roles:
            allowed = Notification.role == role
            if role is Role.CUSTOMER:
                allowed = and_(allowed, Notification.complaint_id.in_(accounts))
            in_role.append(allowed)
        return and_(
            Notification.organization_id == self._organization_id,
            Notification.recipient_user_id == self._actor.user_id,
            or_(*in_role),
        )

    def _position(self, notification_id: UUID) -> ScalarSelect[Any]:
        return (
            select(*_ORDER)
            .where(self._own(), Notification.id == notification_id)
            .correlate(None)
            .scalar_subquery()
        )

    def page(
        self, *, only_unread: bool, after_id: UUID | None, limit: int
    ) -> Sequence[NotificationRecord]:
        job_is_theirs = or_(Notification.role != Role.TECHNICIAN, assigned_to(self._actor))
        closes_at = (
            select(InformationRequest.due_at)
            .where(
                InformationRequest.organization_id == self._organization_id,
                InformationRequest.id == Notification.source_id,
                Notification.type == NotificationType.CONFIRMATION_REMINDER,
            )
            .scalar_subquery()
        )
        statement = (
            select(
                Notification,
                Complaint.reference,
                WorkOrder.reference,
                case((job_is_theirs, Notification.work_order_id)),
                closes_at,
            )
            .join(Complaint, Complaint.id == Notification.complaint_id)
            .outerjoin(
                WorkOrder,
                and_(
                    WorkOrder.organization_id == self._organization_id,
                    WorkOrder.id == Notification.work_order_id,
                ),
            )
            .where(self._own(), Complaint.organization_id == self._organization_id)
        )
        if only_unread:
            statement = statement.where(Notification.read_at.is_(None))
        if after_id is not None:
            statement = statement.where(tuple_(*_ORDER) < self._position(after_id))
        rows = self._session.execute(
            statement.order_by(*(column.desc() for column in _ORDER)).limit(limit)
        )
        return [
            NotificationRecord(
                id=row.id,
                type=row.type,
                role=row.role,
                complaint_id=row.complaint_id,
                complaint_reference=complaint_reference,
                work_order_id=work_order_id,
                work_order_reference=work_order_reference,
                review_id=row.approval_request_id,
                created_at=row.created_at,
                read_at=row.read_at,
                closes_at=closes_at,
            )
            for row, complaint_reference, work_order_reference, work_order_id, closes_at in rows
        ]

    def count_unread(self) -> int:
        return (
            self._session.scalar(
                select(func.count())
                .select_from(Notification)
                .where(self._own(), Notification.read_at.is_(None))
            )
            or 0
        )

    def _find(self, notification_id: UUID) -> None:
        """The same answer for one that does not exist, and for one of somebody else."""
        if not self._session.scalar(
            select(Notification.id).where(self._own(), Notification.id == notification_id)
        ):
            raise NotFoundError()

    def _mark(self, which: ColumnElement[bool]) -> None:
        self._session.execute(
            update(Notification)
            .where(self._own(), Notification.read_at.is_(None), which)
            .values(read_at=func.now())
            .execution_options(synchronize_session=False)
        )

    def mark_read(self, notification_id: UUID) -> None:
        self._find(notification_id)
        self._mark(Notification.id == notification_id)

    def mark_read_up_to(self, notification_id: UUID) -> None:
        self._find(notification_id)
        self._mark(tuple_(*_ORDER) <= self._position(notification_id))

    def switch_emails(self, *, enabled: bool) -> None:
        self._session.execute(
            update(User)
            .where(User.id == self._actor.user_id)
            .values(emails_enabled=enabled)
            .execution_options(synchronize_session=False)
        )

    # --- The end --------------------------------------------------------------------------

    def delete_old(self, *, before: datetime, limit: int) -> int:
        old = (
            self._rows.query()
            .where(Notification.created_at < before)
            .with_only_columns(Notification.id)
            .limit(limit)
        )
        return len(
            self._session.scalars(
                delete(Notification)
                .where(Notification.id.in_(old))
                .returning(Notification.id)
                .execution_options(synchronize_session=False)
            ).all()
        )


class SqlNotificationDirectory:
    """Implements ``app.application.notifications.ports.NotificationDirectory``."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def organizations_with_old(self, *, before: datetime) -> Sequence[UUID]:
        try:
            with self._session_factory() as session:
                return session.scalars(
                    select(Notification.organization_id)
                    .where(Notification.created_at < before)
                    .distinct()
                ).all()
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise
