"""Work orders, assignments, updates, reports, and evidence (Doc 03 §4.8 to §4.12)."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import ActorType
from app.domain.assets.enums import SkillRequirement
from app.domain.evidence.enums import EvidenceStatus, EvidenceType, FileRefusal, FileUse
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import (
    AssignmentStatus,
    BlockerEnd,
    BlockerReason,
    CompletionOutcome,
    ValidationResult,
    WorkOrderStatus,
    WorkUpdateType,
)
from app.infrastructure.database.base import (
    CreatedAtMixin,
    JsonObject,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class WorkOrder(VersionMixin, TimestampMixin, TenantBase):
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
    # When a technician first started. It stays when they are released: from then on, a
    # customer has to ask to cancel (ADR 0006, decision 31).
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]


class WorkOrderRequiredSkill(CreatedAtMixin, TenantBase):
    """A copy of what the asset type needed when the work order was created."""

    __tablename__ = "work_order_required_skills"
    __table_args__ = (
        UniqueConstraint("work_order_id", "skill_id"),
        tenant_fk("work_order_required_skills", "work_order_id", "work_orders"),
        tenant_fk("work_order_required_skills", "skill_id", "skill_catalog"),
    )

    work_order_id: Mapped[UUID]
    skill_id: Mapped[UUID]
    requirement: Mapped[SkillRequirement] = mapped_column(
        enum_type(SkillRequirement, "requirement")
    )


class TechnicianAssignment(VersionMixin, TimestampMixin, TenantBase):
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
        # One person is responsible at a time.
        Index(
            "uq_technician_assignments_open",
            "work_order_id",
            unique=True,
            postgresql_where=text("status IN ('approved', 'active')"),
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


class WorkOrderUpdate(CreatedAtMixin, TenantBase):
    """What a technician saw or did. Rows are only ever added, and stay after a release."""

    __tablename__ = "work_order_updates"
    __table_args__ = (
        tenant_fk("work_order_updates", "work_order_id", "work_orders"),
        CheckConstraint(
            "(update_type = 'measurement') = (value IS NOT NULL)", name="measurement_has_value"
        ),
        CheckConstraint("(value IS NULL) = (unit IS NULL)", name="value_has_unit"),
        Index(None, "work_order_id", "created_at"),
    )

    work_order_id: Mapped[UUID]
    author_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    update_type: Mapped[WorkUpdateType] = mapped_column(enum_type(WorkUpdateType, "update_type"))
    description: Mapped[str]
    # Exactly as it was sent: never rounded or converted.
    value: Mapped[Decimal | None]
    unit: Mapped[str | None]
    observed_at: Mapped[datetime | None]


class WorkOrderBlocker(CreatedAtMixin, TenantBase):
    """Why a technician cannot go on. It is no status of the job (ADR 0013). ``created_at`` is
    when it was reported. The row stays after the end."""

    __tablename__ = "work_order_blockers"
    __table_args__ = (
        tenant_fk("work_order_blockers", "work_order_id", "work_orders"),
        CheckConstraint("(ended_at IS NULL) = (ended_how IS NULL)", name="end_is_complete"),
        CheckConstraint(
            "ended_by_user_id IS NULL OR ended_at IS NOT NULL", name="only_ended_has_ender"
        ),
        CheckConstraint(
            "ended_how <> 'by_technician' OR ended_by_user_id IS NOT NULL",
            name="technician_is_known",
        ),
        # One at a time.
        Index(
            "uq_work_order_blockers_open",
            "work_order_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index(None, "work_order_id", "created_at"),
    )

    work_order_id: Mapped[UUID]
    reason: Mapped[BlockerReason] = mapped_column(enum_type(BlockerReason, "reason"))
    description: Mapped[str]
    reported_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    ended_at: Mapped[datetime | None]
    # Empty when no person did it.
    ended_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    ended_how: Mapped[BlockerEnd | None] = mapped_column(enum_type(BlockerEnd, "ended_how"))


class CompletionSubmission(CreatedAtMixin, TenantBase):
    """One version of a technician's report. Never edited: a correction is a new version."""

    __tablename__ = "completion_submissions"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("work_order_id", "version"),
        tenant_fk("completion_submissions", "work_order_id", "work_orders"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "validation_result <> 'complete' OR outcome = 'fixed'"
            " OR (outcome = 'not_fixed' AND outcome_explanation IS NOT NULL)",
            name="complete_has_outcome",
        ),
    )

    work_order_id: Mapped[UUID]
    version: Mapped[int]
    submitted_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    work_performed: Mapped[list[str]] = mapped_column(JSONB)
    observations: Mapped[list[str]] = mapped_column(JSONB)
    parts_used: Mapped[list[str]] = mapped_column(JSONB)
    outcome: Mapped[CompletionOutcome | None] = mapped_column(
        enum_type(CompletionOutcome, "outcome")
    )
    outcome_explanation: Mapped[str | None]
    technician_notes: Mapped[str | None]
    evidence_item_ids: Mapped[list[str]] = mapped_column(JSONB)
    validation_result: Mapped[ValidationResult] = mapped_column(
        enum_type(ValidationResult, "validation_result")
    )
    missing_fields: Mapped[list[str]] = mapped_column(JSONB)


class CompletionReport(CreatedAtMixin, TenantBase):
    """What the customer reads about a finished job (ADR 0015). Saved when an admin accepts the
    technician's report, and never edited. ``content`` is everything that is shown, except the
    files. The other columns say where it came from.
    """

    __tablename__ = "completion_reports"
    __table_args__ = (
        # Only one report of a job is ever accepted.
        UniqueConstraint("work_order_id"),
        tenant_fk("completion_reports", "complaint_id", "complaints"),
        tenant_fk("completion_reports", "work_order_id", "work_orders"),
        tenant_fk("completion_reports", "completion_submission_id", "completion_submissions"),
        # Who accepted it, when, and with which comment.
        tenant_fk("completion_reports", "approval_request_id", "approval_requests"),
        Index(None, "organization_id", "complaint_id"),
    )

    complaint_id: Mapped[UUID]
    work_order_id: Mapped[UUID]
    completion_submission_id: Mapped[UUID]
    approval_request_id: Mapped[UUID]
    # The version of the rules that made it.
    generator: Mapped[str]
    content: Mapped[JsonObject] = mapped_column(JSONB)
    # Which lines of the technician's report the admin hid or added, by their place.
    choices: Mapped[JsonObject] = mapped_column(JSONB)
    # The technician's files that the customer may open.
    evidence_item_ids: Mapped[list[str]] = mapped_column(JSONB)


class EvidenceItem(TimestampMixin, TenantBase):
    """Metadata only. The file itself is in the file storage (ADR 0008).

    The row is saved before the file, so a stored file always has a row. A row without
    ``used_for`` is a draft that only its uploader can use.
    """

    __tablename__ = "evidence_items"
    __table_args__ = (
        UniqueConstraint("storage_key"),
        tenant_fk("evidence_items", "complaint_id", "complaints"),
        tenant_fk("evidence_items", "work_order_id", "work_orders"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("checksum_sha256 ~ '^[0-9a-f]{64}$'", name="checksum_format"),
        CheckConstraint("status <> 'refused' OR refusal IS NOT NULL", name="refused_has_refusal"),
        CheckConstraint(
            "char_length(original_file_name) BETWEEN 1 AND 200", name="file_name_length"
        ),
        CheckConstraint("(used_for IS NULL) = (used_by_id IS NULL)", name="use_is_complete"),
        # A technician works on a job, and their files belong to it.
        CheckConstraint(
            "submitted_role <> 'technician' OR work_order_id IS NOT NULL",
            name="technician_file_has_work_order",
        ),
        Index(None, "organization_id", "complaint_id", "created_at"),
        Index(None, "organization_id", "work_order_id", "created_at"),
        # The limit for each person and hour.
        Index(None, "organization_id", "submitted_by_user_id", "created_at"),
        # What the cleanup looks for, in every organization.
        Index(
            "ix_evidence_items_unused",
            "created_at",
            postgresql_where=text("used_for IS NULL OR status <> 'available'"),
        ),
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
    refusal: Mapped[FileRefusal | None] = mapped_column(enum_type(FileRefusal, "refusal"))
    # Virus scans that were started. After each one, the next waits longer.
    check_attempts: Mapped[int] = mapped_column(server_default=text("0"), default=0)
    last_check_at: Mapped[datetime | None]
    # As the person named it, for the screens. Never part of a storage key.
    original_file_name: Mapped[str]
    # Whether it came from the customer's side or from the technician's job.
    submitted_role: Mapped[Role] = mapped_column(enum_type(Role, "submitted_role"))
    used_for: Mapped[FileUse | None] = mapped_column(enum_type(FileUse, "used_for"))
    # The complaint, job, note, answer, review, or report it belongs to.
    used_by_id: Mapped[UUID | None]
