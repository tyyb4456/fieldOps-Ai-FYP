"""What the workflow produces on its way to the assignment review (Doc 03 §4.12, ADR 0011)."""

from uuid import UUID

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.workflows.investigation import InvestigationStatus, UnavailableReason
from app.infrastructure.database.base import (
    CreatedAtMixin,
    JsonObject,
    TenantBase,
    enum_type,
    tenant_fk,
)


class InvestigationReport(CreatedAtMixin, TenantBase):
    """Never edited. One per work order in Phase 7; a reopen has a new work order."""

    __tablename__ = "investigation_reports"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("complaint_id", "version"),
        tenant_fk("investigation_reports", "complaint_id", "complaints"),
        tenant_fk("investigation_reports", "work_order_id", "work_orders"),
        tenant_fk("investigation_reports", "workflow_run_id", "workflow_runs"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "(status = 'unavailable') = (reason IS NOT NULL)", name="unavailable_has_reason"
        ),
        CheckConstraint(
            "searches >= 0 AND model_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0",
            name="counts_not_negative",
        ),
        Index(None, "organization_id", "work_order_id"),
        # For the daily limit of tokens.
        Index(None, "created_at"),
    )

    complaint_id: Mapped[UUID]
    work_order_id: Mapped[UUID]
    workflow_run_id: Mapped[UUID | None]
    version: Mapped[int]
    status: Mapped[InvestigationStatus] = mapped_column(enum_type(InvestigationStatus, "status"))
    reason: Mapped[UnavailableReason | None] = mapped_column(enum_type(UnavailableReason, "reason"))
    summary: Mapped[str]
    # Hypotheses, recommended checks, safety cautions, confidence.
    findings: Mapped[JsonObject]
    # Source references of the cited evidence (document version and chunk IDs).
    evidence: Mapped[list[JsonObject]] = mapped_column(JSONB)
    searches: Mapped[int]
    model_calls: Mapped[int]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    model: Mapped[str | None]


class TechnicianRecommendation(CreatedAtMixin, TenantBase):
    """A ranked list of who may do the job, as it was then. It assigns nobody."""

    __tablename__ = "technician_recommendations"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("complaint_id", "version"),
        tenant_fk("technician_recommendations", "complaint_id", "complaints"),
        tenant_fk("technician_recommendations", "work_order_id", "work_orders"),
        tenant_fk("technician_recommendations", "investigation_report_id", "investigation_reports"),
        CheckConstraint("version > 0", name="version_positive"),
        Index(None, "organization_id", "work_order_id"),
    )

    complaint_id: Mapped[UUID]
    work_order_id: Mapped[UUID]
    investigation_report_id: Mapped[UUID | None]
    version: Mapped[int]
    ranking_version: Mapped[str]
    # Technician profile ID, rank, reasons, and a snapshot of the facts.
    candidates: Mapped[list[JsonObject]] = mapped_column(JSONB)
    ineligible_counts: Mapped[JsonObject]
    warnings: Mapped[list[str]] = mapped_column(JSONB)
    # Admins' comments on earlier rejections. Staff only.
    feedback: Mapped[list[str]] = mapped_column(JSONB)
