"""What people hear of in the app (Doc 03 §4.13)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.notifications.enums import NotificationType
from app.domain.organizations.enums import Role
from app.infrastructure.database.base import CreatedAtMixin, TenantBase, enum_type, tenant_fk


class Notification(CreatedAtMixin, TenantBase):
    """One change for one person. It has no text: the app makes the words from the type."""

    __tablename__ = "notifications"
    __table_args__ = (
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
