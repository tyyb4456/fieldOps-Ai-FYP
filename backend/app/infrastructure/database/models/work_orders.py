"""Work orders, assignments, and evidence (Doc 03 §4.8 to §4.10)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import ActorType
from app.domain.evidence.enums import EvidenceStatus, EvidenceType
from app.domain.work_orders.enums import AssignmentStatus, WorkOrderStatus
from app.infrastructure.database.base import (
    Base,
    IdMixin,
    JsonObject,
    TenantMixin,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class WorkOrder(IdMixin, TenantMixin, VersionMixin, TimestampMixin, Base):
    __tablename__ = "work_orders"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "reference"),
        tenant_fk("work_orders", "complaint_id", "complaints"),
        CheckConstraint("scheduled_end > scheduled_start", name="schedule_order"),
        # At most one open work order per complaint (Doc 03 §4.8).
        Index(
            "uq_work_orders_open_per_complaint",
            "complaint_id",
            unique=True,
            postgresql_where=text("status NOT IN ('completed', 'cancelled')"),
        ),
        Index(None, "organization_id", "complaint_id", "status"),
        Index(None, "organization_id", "status", "created_at"),
    )

    complaint_id: Mapped[UUID]
    reference: Mapped[str]
    status: Mapped[WorkOrderStatus] = mapped_column(
        enum_type(WorkOrderStatus, "status"), default=WorkOrderStatus.CREATED
    )
    instructions: Mapped[str | None]
    scheduled_start: Mapped[datetime | None]
    scheduled_end: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]


class TechnicianAssignment(IdMixin, TenantMixin, VersionMixin, TimestampMixin, Base):
    """The approver, time, and reason are in ``approval_decisions`` (ADR 0004)."""

    __tablename__ = "technician_assignments"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        tenant_fk("technician_assignments", "work_order_id", "work_orders"),
        tenant_fk("technician_assignments", "technician_profile_id", "technician_profiles"),
        CheckConstraint(
            "(proposed_by_type = 'user') = (proposed_by_user_id IS NOT NULL)",
            name="user_proposer_has_id",
        ),
        Index(
            "ix_technician_assignments_workload",
            "organization_id",
            "technician_profile_id",
            "status",
        ),
        Index(None, "organization_id", "work_order_id"),
    )

    work_order_id: Mapped[UUID]
    technician_profile_id: Mapped[UUID]
    status: Mapped[AssignmentStatus] = mapped_column(
        enum_type(AssignmentStatus, "status"), default=AssignmentStatus.PROPOSED
    )
    proposed_by_type: Mapped[ActorType] = mapped_column(enum_type(ActorType, "proposed_by_type"))
    proposed_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    rationale: Mapped[str | None]
    criteria_snapshot: Mapped[JsonObject | None]
    assigned_at: Mapped[datetime | None]
    accepted_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]


class EvidenceItem(IdMixin, TenantMixin, TimestampMixin, Base):
    """Metadata only. The file itself is in object storage."""

    __tablename__ = "evidence_items"
    __table_args__ = (
        UniqueConstraint("storage_key"),
        tenant_fk("evidence_items", "complaint_id", "complaints"),
        tenant_fk("evidence_items", "work_order_id", "work_orders"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("checksum_sha256 ~ '^[0-9a-f]{64}$'", name="checksum_format"),
        Index(None, "organization_id", "complaint_id", "created_at"),
        Index(None, "organization_id", "work_order_id", "created_at"),
    )

    complaint_id: Mapped[UUID]
    work_order_id: Mapped[UUID | None]
    submitted_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    evidence_type: Mapped[EvidenceType] = mapped_column(enum_type(EvidenceType, "evidence_type"))
    # Created by the server, never taken from the client (Doc 11 §9.1).
    storage_key: Mapped[str]
    content_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str]
    description: Mapped[str | None]
    captured_at: Mapped[datetime | None]
    status: Mapped[EvidenceStatus] = mapped_column(
        enum_type(EvidenceStatus, "status"), default=EvidenceStatus.PENDING
    )
