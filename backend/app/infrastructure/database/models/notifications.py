"""What people hear of in the app (Doc 03 §4.13)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.notifications.enums import EmailStatus, NotificationType
from app.domain.organizations.enums import Role
from app.infrastructure.database.base import (
    CreatedAtMixin,
    TenantBase,
    TimestampMixin,
    enum_type,
    tenant_fk,
)


class Notification(CreatedAtMixin, TenantBase):
    """One change for one person. It has no text: the app makes the words from the type."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        # Whatever is repeated, a person hears of one record only once.
        UniqueConstraint("recipient_user_id", "type", "source_id"),
        tenant_fk("notifications", "complaint_id", "complaints"),
        tenant_fk("notifications", "work_order_id", "work_orders"),
        tenant_fk("notifications", "approval_request_id", "approval_requests"),
        Index(None, "organization_id", "recipient_user_id", "created_at", "id"),
        Index(
            "ix_notifications_unread",
            "organization_id",
            "recipient_user_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        # What the cleanup looks for, in every organization.
        Index(None, "created_at"),
    )

    recipient_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # As whom they hear of it. A person can have several roles.
    role: Mapped[Role] = mapped_column(enum_type(Role, "role"))
    type: Mapped[NotificationType] = mapped_column(enum_type(NotificationType, "type"))
    # The change of the status, review, question, assignment, or blocker.
    source_id: Mapped[UUID]
    complaint_id: Mapped[UUID]
    work_order_id: Mapped[UUID | None]
    approval_request_id: Mapped[UUID | None]
    read_at: Mapped[datetime | None]


class NotificationEmail(TimestampMixin, TenantBase):
    """The delivery of one notification by email. It has neither the address nor the text: both
    are made when it is sent. Whatever happens here, the notification in the app stays."""

    __tablename__ = "notification_emails"
    __table_args__ = (
        UniqueConstraint("notification_id"),
        # It goes with its notification, after 90 days.
        tenant_fk("notification_emails", "notification_id", "notifications", ondelete="CASCADE"),
        CheckConstraint("(claimed_by IS NULL) = (claimed_until IS NULL)", name="claim_is_complete"),
        CheckConstraint("(status = 'sent') = (sent_at IS NOT NULL)", name="sent_has_time"),
        CheckConstraint(
            "(status IN ('failed', 'skipped')) = (reason IS NOT NULL)", name="end_has_reason"
        ),
        CheckConstraint("send_number >= 0", name="send_number_not_negative"),
        # What the regular job looks for, in every organization.
        Index(
            "ix_notification_emails_pending",
            "updated_at",
            postgresql_where=text("status = 'pending'"),
        ),
        # What admins see.
        Index(
            "ix_notification_emails_failed",
            "organization_id",
            "updated_at",
            "id",
            postgresql_where=text("status = 'failed'"),
        ),
    )

    notification_id: Mapped[UUID]
    status: Mapped[EmailStatus] = mapped_column(
        enum_type(EmailStatus, "status"), default=EmailStatus.PENDING
    )
    # Why it was skipped, or the name of the error. Never the text of the provider.
    reason: Mapped[str | None]
    # How often an admin asked for it again.
    send_number: Mapped[int] = mapped_column(default=0)
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Since when it may have been sent without our knowledge.
    unclear_since: Mapped[datetime | None]
    provider_message_id: Mapped[str | None]
    sent_at: Mapped[datetime | None]
    # The worker that is sending it at this moment.
    claimed_by: Mapped[str | None]
    claimed_until: Mapped[datetime | None]
