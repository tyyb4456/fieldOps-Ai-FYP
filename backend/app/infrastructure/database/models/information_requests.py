"""Questions to a person, and their answers (Doc 03 §4.16)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import ActorType
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
    InformationRequestStatus,
    SubmittedVia,
)
from app.domain.organizations.enums import Role
from app.infrastructure.database.base import (
    CreatedAtMixin,
    JsonObject,
    TenantBase,
    TimestampMixin,
    enum_type,
    tenant_fk,
)


class InformationRequest(TimestampMixin, TenantBase):
    __tablename__ = "information_requests"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        # One question per cause, so a repeated event cannot ask twice.
        UniqueConstraint("approval_request_id", "version"),
        UniqueConstraint("completion_submission_id", "version"),
        tenant_fk("information_requests", "complaint_id", "complaints"),
        tenant_fk("information_requests", "work_order_id", "work_orders"),
        tenant_fk("information_requests", "approval_request_id", "approval_requests"),
        tenant_fk("information_requests", "completion_submission_id", "completion_submissions"),
        CheckConstraint(
            "num_nonnulls(approval_request_id, completion_submission_id) = 1", name="one_cause"
        ),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("addressee_role IN ('customer', 'technician')", name="addressee_can_act"),
        CheckConstraint(
            "(requested_by_type = 'user') = (requested_by_user_id IS NOT NULL)",
            name="user_requester_has_id",
        ),
        Index(
            "uq_information_requests_open",
            "complaint_id",
            "kind",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index(None, "organization_id", "status", "created_at"),
        Index(None, "addressee_user_id", "status"),
        # What ``close-unconfirmed`` looks for.
        Index(
            "ix_information_requests_open_due",
            "due_at",
            "id",
            postgresql_where=text("status = 'open' AND due_at IS NOT NULL"),
        ),
    )

    complaint_id: Mapped[UUID]
    work_order_id: Mapped[UUID | None]
    kind: Mapped[InformationRequestKind] = mapped_column(enum_type(InformationRequestKind, "kind"))
    # Any member of the customer account may answer a customer's request (ADR 0006).
    addressee_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    addressee_role: Mapped[Role] = mapped_column(enum_type(Role, "addressee_role"))
    requested_by_type: Mapped[ActorType] = mapped_column(enum_type(ActorType, "requested_by_type"))
    requested_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    source: Mapped[InformationRequestSource] = mapped_column(
        enum_type(InformationRequestSource, "source")
    )
    # The review or the report that caused it.
    approval_request_id: Mapped[UUID | None]
    completion_submission_id: Mapped[UUID | None]
    prompt: Mapped[str]
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    status: Mapped[InformationRequestStatus] = mapped_column(
        enum_type(InformationRequestStatus, "status"), default=InformationRequestStatus.OPEN
    )
    version: Mapped[int] = mapped_column(default=1)
    due_at: Mapped[datetime | None]
    reminder_count: Mapped[int] = mapped_column(default=0)
    last_reminder_at: Mapped[datetime | None]


class InformationResponse(CreatedAtMixin, TenantBase):
    """Only accepted answers are stored, and they are never edited."""

    __tablename__ = "information_responses"
    __table_args__ = (
        tenant_fk("information_responses", "information_request_id", "information_requests"),
        Index(None, "information_request_id", "created_at"),
    )

    information_request_id: Mapped[UUID]
    request_version: Mapped[int]
    submitted_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    submitted_via: Mapped[SubmittedVia] = mapped_column(enum_type(SubmittedVia, "submitted_via"))
    answers: Mapped[JsonObject]
    evidence_item_ids: Mapped[list[str]] = mapped_column(JSONB)
