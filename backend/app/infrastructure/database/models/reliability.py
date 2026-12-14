"""Workflow runs, outbox, idempotency, and audit (Doc 03 §6 to §8, §12).

``workflow_leases`` arrives in Phase 7 (ADR 0004).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import ActionSource, ActorType, AuditOutcome, IdempotencyStatus, OutboxStatus
from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind
from app.infrastructure.database.base import (
    CreatedAtMixin,
    JsonObject,
    TenantBase,
    TimestampMixin,
    enum_type,
    tenant_fk,
)


class WorkflowRun(TimestampMixin, TenantBase):
    """``id`` is also the LangGraph thread ID."""

    __tablename__ = "workflow_runs"
    __table_args__ = (
        UniqueConstraint("complaint_id", "run_number"),
        tenant_fk("workflow_runs", "complaint_id", "complaints"),
        CheckConstraint("run_number > 0", name="run_number_positive"),
        CheckConstraint("(run_number = 1) = (run_kind = 'initial')", name="first_run_is_initial"),
        # Resuming against the wrong graph ends a thread silently (Doc 06 §14). A run
        # cancelled before it started has no version.
        CheckConstraint(
            "execution_status IN ('pending', 'cancelled') OR graph_version IS NOT NULL",
            name="started_run_has_graph_version",
        ),
        Index(None, "organization_id", "execution_status", "updated_at"),
    )

    complaint_id: Mapped[UUID]
    run_number: Mapped[int]
    run_kind: Mapped[WorkflowRunKind] = mapped_column(enum_type(WorkflowRunKind, "run_kind"))
    graph_version: Mapped[str | None]
    execution_status: Mapped[WorkflowExecutionStatus] = mapped_column(
        enum_type(WorkflowExecutionStatus, "execution_status"),
        default=WorkflowExecutionStatus.PENDING,
    )
    current_stage: Mapped[str | None]
    last_error_code: Mapped[str | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class OutboxEvent(CreatedAtMixin, TenantBase):
    """``id`` is the event ID. The dispatcher (Phase 3) uses the claim columns."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="attempt_count_not_negative"),
        CheckConstraint("(claimed_by IS NULL) = (claimed_until IS NULL)", name="claim_is_complete"),
        CheckConstraint(
            "(status = 'dispatched') = (dispatched_at IS NOT NULL)", name="dispatched_has_time"
        ),
        Index(
            "ix_outbox_events_pending",
            "available_at",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(None, "organization_id", "aggregate_type", "aggregate_id"),
    )

    event_type: Mapped[str]
    schema_version: Mapped[int] = mapped_column(default=1)
    aggregate_type: Mapped[str]
    aggregate_id: Mapped[UUID]
    payload: Mapped[JsonObject]
    status: Mapped[OutboxStatus] = mapped_column(
        enum_type(OutboxStatus, "status"), default=OutboxStatus.PENDING
    )
    attempt_count: Mapped[int] = mapped_column(default=0)
    available_at: Mapped[datetime] = mapped_column(server_default=func.now())
    claimed_by: Mapped[str | None]
    claimed_until: Mapped[datetime | None]
    dispatched_at: Mapped[datetime | None]
    last_error: Mapped[str | None]
    correlation_id: Mapped[str | None]


class EventReceipt(CreatedAtMixin, TenantBase):
    """This consumer is done with this event. Several can be interested in the same event.

    ``event_id`` has no foreign key, so old events can be removed before their receipts.
    """

    __tablename__ = "event_receipts"
    __table_args__ = (UniqueConstraint("event_id", "consumer"),)

    event_id: Mapped[UUID]
    consumer: Mapped[str]


class IdempotencyRecord(CreatedAtMixin, TenantBase):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        # System actors have no ID, and two NULLs must count as the same actor.
        UniqueConstraint(
            "organization_id",
            "actor_type",
            "actor_id",
            "operation",
            "key",
            name="uq_idempotency_records_scope",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("(actor_type = 'user') = (actor_id IS NOT NULL)", name="user_actor_has_id"),
        CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)", name="completed_has_time"
        ),
        Index(None, "created_at"),
    )

    actor_type: Mapped[ActorType] = mapped_column(enum_type(ActorType, "actor_type"))
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    operation: Mapped[str]
    key: Mapped[str]
    request_fingerprint: Mapped[str]
    status: Mapped[IdempotencyStatus] = mapped_column(
        enum_type(IdempotencyStatus, "status"), default=IdempotencyStatus.IN_PROGRESS
    )
    resource_id: Mapped[UUID | None]
    result: Mapped[JsonObject | None]
    completed_at: Mapped[datetime | None]


class AuditEvent(CreatedAtMixin, TenantBase):
    """Rows are only ever added."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("(actor_type = 'user') = (actor_id IS NOT NULL)", name="user_actor_has_id"),
        Index(
            "ix_audit_events_resource",
            "organization_id",
            "resource_type",
            "resource_id",
            "created_at",
        ),
        Index(None, "organization_id", "created_at"),
    )

    actor_type: Mapped[ActorType] = mapped_column(enum_type(ActorType, "actor_type"))
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    source: Mapped[ActionSource] = mapped_column(enum_type(ActionSource, "source"))
    action: Mapped[str]
    resource_type: Mapped[str]
    resource_id: Mapped[UUID | None]
    outcome: Mapped[AuditOutcome] = mapped_column(enum_type(AuditOutcome, "outcome"))
    reason: Mapped[str | None]
    changes: Mapped[JsonObject | None]
    request_id: Mapped[str | None]
