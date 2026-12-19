"""Approval requests and decisions (Doc 03 §4.7, ADR 0004)."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import ActorType
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.infrastructure.database.base import (
    CreatedAtMixin,
    TenantBase,
    TimestampMixin,
    enum_type,
    tenant_fk,
)


class ApprovalRequest(TimestampMixin, TenantBase):
    __tablename__ = "approval_requests"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("complaint_id", "approval_type", "version"),
        tenant_fk("approval_requests", "complaint_id", "complaints"),
        tenant_fk("approval_requests", "work_order_id", "work_orders"),
        tenant_fk("approval_requests", "technician_assignment_id", "technician_assignments"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "(approval_type = 'complaint_review') = (kind IS NOT NULL)",
            name="complaint_review_has_kind",
        ),
        tenant_fk("approval_requests", "completion_submission_id", "completion_submissions"),
        # Not a technician: the review also exists when nobody is eligible (ADR 0006).
        CheckConstraint(
            "approval_type <> 'assignment_review' OR work_order_id IS NOT NULL",
            name="assignment_review_has_work_order",
        ),
        CheckConstraint(
            "approval_type <> 'report_review' OR completion_submission_id IS NOT NULL",
            name="report_review_has_submission",
        ),
        tenant_fk("approval_requests", "recommendation_id", "technician_recommendations"),
        # The round of an assignment review (ADR 0011 decisions 10 to 12).
        CheckConstraint(
            "(approval_type = 'assignment_review') = (attempt IS NOT NULL)",
            name="assignment_review_has_attempt",
        ),
        CheckConstraint("attempt IS NULL OR attempt > 0", name="attempt_positive"),
        CheckConstraint(
            "approval_type = 'assignment_review' OR"
            " (NOT manual_selection AND recommendation_id IS NULL)",
            name="only_assignment_review_has_round",
        ),
        CheckConstraint(
            "(requested_by_type = 'user') = (requested_by_user_id IS NOT NULL)",
            name="user_requester_has_id",
        ),
        Index(
            "uq_approval_requests_pending",
            "complaint_id",
            "approval_type",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index(None, "organization_id", "status", "created_at"),
        Index(None, "assigned_approver_user_id", "status"),
    )

    approval_type: Mapped[ApprovalType] = mapped_column(enum_type(ApprovalType, "approval_type"))
    kind: Mapped[ReviewKind | None] = mapped_column(enum_type(ReviewKind, "kind"))
    complaint_id: Mapped[UUID]
    work_order_id: Mapped[UUID | None]
    # The assignment that an approval created.
    technician_assignment_id: Mapped[UUID | None]
    # The report that is reviewed.
    completion_submission_id: Mapped[UUID | None]
    # The review version people decide on, not an optimistic-lock counter.
    version: Mapped[int]
    status: Mapped[ApprovalStatus] = mapped_column(
        enum_type(ApprovalStatus, "status"), default=ApprovalStatus.PENDING
    )
    requested_by_type: Mapped[ActorType] = mapped_column(enum_type(ActorType, "requested_by_type"))
    requested_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    assigned_approver_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    # Why the requester asks, for example why the customer wants to cancel.
    reason: Mapped[str | None]
    # Why it was closed without a decision. The customer can read it.
    closed_reason: Mapped[str | None]
    # Only for an assignment review: the ranked list it shows, which try it is since the work
    # order was created or released, and whether the admin must now choose by hand.
    recommendation_id: Mapped[UUID | None]
    attempt: Mapped[int | None]
    manual_selection: Mapped[bool] = mapped_column(default=False, server_default=text("false"))


class ApprovalDecision(CreatedAtMixin, TenantBase):
    """One per request, never edited. ``created_at`` is the decision time."""

    __tablename__ = "approval_decisions"
    __table_args__ = (
        UniqueConstraint("approval_request_id"),
        tenant_fk("approval_decisions", "approval_request_id", "approval_requests"),
    )

    approval_request_id: Mapped[UUID]
    outcome: Mapped[DecisionOutcome] = mapped_column(enum_type(DecisionOutcome, "outcome"))
    decided_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None]
