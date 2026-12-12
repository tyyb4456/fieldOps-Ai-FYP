"""Complaints and their status history (Doc 03 §4.5, §4.6).

The closing-the-loop columns (Doc 03 §4.18) arrive in Phase 3 with their use cases.
"""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import ActorType
from app.domain.complaints.enums import ComplaintStatus
from app.infrastructure.database.base import (
    Base,
    CreatedAtMixin,
    IdMixin,
    JsonObject,
    TenantMixin,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class Complaint(IdMixin, TenantMixin, VersionMixin, TimestampMixin, Base):
    __tablename__ = "complaints"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "reference"),
        # One intake conversation creates at most one complaint.
        UniqueConstraint("conversation_id"),
        tenant_fk("complaints", "customer_account_id", "customer_accounts"),
        tenant_fk("complaints", "conversation_id", "conversations"),
        tenant_fk("complaints", "asset_id", "assets"),
        Index(None, "organization_id", "customer_account_id", "created_at"),
        Index(None, "organization_id", "status", "created_at"),
        Index(None, "organization_id", "asset_id"),
    )

    reference: Mapped[str]
    customer_account_id: Mapped[UUID]
    created_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    conversation_id: Mapped[UUID | None]
    asset_id: Mapped[UUID | None]
    description: Mapped[str]
    summary: Mapped[str | None]
    symptoms: Mapped[JsonObject] = mapped_column(default=dict, server_default=text("'{}'"))
    status: Mapped[ComplaintStatus] = mapped_column(
        enum_type(ComplaintStatus, "status"), default=ComplaintStatus.PENDING_ADMIN_REVIEW
    )


class ComplaintStatusHistory(IdMixin, TenantMixin, CreatedAtMixin, Base):
    """Rows are only ever added."""

    __tablename__ = "complaint_status_history"
    __table_args__ = (
        tenant_fk("complaint_status_history", "complaint_id", "complaints"),
        CheckConstraint("(actor_type = 'user') = (actor_id IS NOT NULL)", name="user_actor_has_id"),
        Index(None, "complaint_id", "created_at"),
    )

    complaint_id: Mapped[UUID]
    # NULL for the first row, when the complaint is created.
    previous_status: Mapped[ComplaintStatus | None] = mapped_column(
        enum_type(ComplaintStatus, "previous_status")
    )
    new_status: Mapped[ComplaintStatus] = mapped_column(enum_type(ComplaintStatus, "new_status"))
    actor_type: Mapped[ActorType] = mapped_column(enum_type(ActorType, "actor_type"))
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None]
    correlation_id: Mapped[str | None]
