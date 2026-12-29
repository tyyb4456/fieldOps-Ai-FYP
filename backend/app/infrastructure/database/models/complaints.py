"""Complaints, their history, notes, and reference numbers (Doc 03 §4.5, §4.6, §4.18)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import ActorType
from app.domain.complaints.enums import (
    CancelReason,
    ClosedBy,
    ComplaintStatus,
    Priority,
    RelationKind,
    Severity,
)
from app.domain.organizations.enums import Role
from app.infrastructure.database.base import (
    CreatedAtMixin,
    JsonObject,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class Complaint(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "complaints"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "reference"),
        # One intake conversation creates at most one complaint.
        UniqueConstraint("conversation_id"),
        tenant_fk("complaints", "customer_account_id", "customer_accounts"),
        tenant_fk("complaints", "conversation_id", "conversations"),
        tenant_fk("complaints", "asset_id", "assets"),
        tenant_fk("complaints", "related_complaint_id", "complaints"),
        CheckConstraint(
            "(completed_at IS NULL) = (closed_by IS NULL)", name="completed_by_someone"
        ),
        CheckConstraint(
            "(cancelled_at IS NULL) = (cancel_reason_code IS NULL)", name="cancelled_has_reason"
        ),
        CheckConstraint(
            "(related_complaint_id IS NULL) = (relation_kind IS NULL)", name="relation_is_complete"
        ),
        CheckConstraint("related_complaint_id <> id", name="not_related_to_itself"),
        CheckConstraint("reopen_count >= 0", name="reopen_count_not_negative"),
        Index(None, "organization_id", "customer_account_id", "created_at"),
        Index(None, "organization_id", "status", "created_at"),
        Index(None, "organization_id", "created_at", "id"),
        Index(None, "organization_id", "status", "status_changed_at"),
        Index(None, "organization_id", "asset_id"),
        Index(None, "related_complaint_id"),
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
    # When it got its current status: the time of its newest status history row.
    status_changed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    severity: Mapped[Severity | None] = mapped_column(enum_type(Severity, "severity"))
    priority: Mapped[Priority] = mapped_column(
        enum_type(Priority, "priority"), default=Priority.NORMAL
    )
    # Both stay when a completed complaint is reopened: if the admin rejects that, the
    # earlier outcome stands.
    completed_at: Mapped[datetime | None]
    closed_by: Mapped[ClosedBy | None] = mapped_column(enum_type(ClosedBy, "closed_by"))
    reopen_count: Mapped[int] = mapped_column(default=0)
    last_reopened_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancelled_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    cancel_reason_code: Mapped[CancelReason | None] = mapped_column(
        enum_type(CancelReason, "cancel_reason_code")
    )
    cancel_reason_text: Mapped[str | None]
    related_complaint_id: Mapped[UUID | None]
    relation_kind: Mapped[RelationKind | None] = mapped_column(
        enum_type(RelationKind, "relation_kind")
    )
    # Since then its words and files are gone, by their age or on request (ADR 0016).
    content_deleted_at: Mapped[datetime | None]


class ComplaintStatusHistory(CreatedAtMixin, TenantBase):
    """Rows are only ever added."""

    __tablename__ = "complaint_status_history"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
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
    # The customer can read this. Internal reasons belong in the audit log.
    reason: Mapped[str | None]
    correlation_id: Mapped[str | None]


class ComplaintNote(CreatedAtMixin, TenantBase):
    """More details from a customer. Rows are only ever added."""

    __tablename__ = "complaint_notes"
    __table_args__ = (
        tenant_fk("complaint_notes", "complaint_id", "complaints"),
        Index(None, "complaint_id", "created_at"),
    )

    complaint_id: Mapped[UUID]
    author_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    author_role: Mapped[Role] = mapped_column(enum_type(Role, "author_role"))
    body: Mapped[str]
    evidence_item_ids: Mapped[list[str]] = mapped_column(JSONB)


class ReferenceCounter(TimestampMixin, TenantBase):
    """The last number used in an organization, for ``FO-12`` and ``WO-12``."""

    __tablename__ = "reference_counters"
    __table_args__ = (
        UniqueConstraint("organization_id", "prefix"),
        CheckConstraint("last_number >= 0", name="last_number_not_negative"),
    )

    prefix: Mapped[str]
    last_number: Mapped[int]
