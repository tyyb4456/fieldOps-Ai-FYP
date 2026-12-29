"""Workflow runs and leases, outbox, idempotency, audit, and failed tasks (Doc 03 §4.15, §6 to
§8, §12)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.common.types import (
    ActionSource,
    ActorType,
    AuditOutcome,
    IdempotencyStatus,
    OutboxStatus,
    TaskFailureStatus,
)
from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind
from app.infrastructure.database.base import (
    Base,
    CreatedAtMixin,
    IdMixin,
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
        UniqueConstraint("organization_id", "id"),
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
        # What the reconciler and the state look for, in every organization (ADR 0016).
        Index(
            "ix_workflow_runs_open",
            "execution_status",
            "updated_at",
            postgresql_where=text(
                "execution_status IN ('pending', 'running', 'waiting_for_human',"
                " 'waiting_for_external_input', 'failed')"
            ),
        ),
        # Runs whose checkpoints are still to be deleted (ADR 0011, recommendation 16).
        Index(
            "ix_workflow_runs_with_checkpoints",
            "finished_at",
            postgresql_where=text(
                "execution_status IN ('completed', 'cancelled') AND checkpoints_deleted_at IS NULL"
            ),
        ),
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
    # The wake key of the interrupt the run waits in, such as ``review:<id>``. Only for people
    # who look; the checkpoint decides.
    waiting_for: Mapped[str | None]
    # How often the reconciler sent it on since it last made progress (Doc 08 §15). At the
    # limit the reconciler stops, and the sweep marks the run as failed.
    recover_count: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    last_error_code: Mapped[str | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    # The hourly job deleted its checkpoints; the business records stay.
    checkpoints_deleted_at: Mapped[datetime | None]


class WorkflowLease(TimestampMixin, TenantBase):
    """Who may advance a run now (Doc 06 §13). ``id`` is the run's ID.

    The fencing token goes up by one with each new holder. A use case that writes for the
    workflow checks it in its own transaction, so a worker that lost the lease cannot write.
    """

    __tablename__ = "workflow_leases"
    __table_args__ = (
        tenant_fk("workflow_leases", "id", "workflow_runs"),
        CheckConstraint("fencing_token > 0", name="fencing_token_positive"),
        CheckConstraint("(owner IS NULL) = (lease_until IS NULL)", name="lease_is_complete"),
        Index(None, "lease_until"),
    )

    owner: Mapped[str | None]
    fencing_token: Mapped[int] = mapped_column(BigInteger)
    lease_until: Mapped[datetime | None]
    heartbeat_at: Mapped[datetime | None]


class TaskFailure(IdMixin, Base):
    """A task or event that gave up, with IDs only (Doc 08 §17).

    One open row per failing thing: a repeat raises ``attempts``. Some tasks belong to no
    organization, so this is not a tenant table, and only infrastructure code writes it.
    """

    __tablename__ = "task_failures"
    __table_args__ = (
        Index(
            "uq_task_failures_open_key",
            "failure_key",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        CheckConstraint("attempts > 0", name="attempts_positive"),
        CheckConstraint("(status = 'open') = (resolved_at IS NULL)", name="resolved_has_time"),
        Index(None, "status", "last_failed_at"),
    )

    organization_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id"))
    task_name: Mapped[str]
    # The task name and the IDs of what failed.
    failure_key: Mapped[str]
    # IDs only, never text of a person.
    reference: Mapped[JsonObject]
    error_class: Mapped[str]
    attempts: Mapped[int] = mapped_column(default=1)
    first_failed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_failed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    status: Mapped[TaskFailureStatus] = mapped_column(
        enum_type(TaskFailureStatus, "status"), default=TaskFailureStatus.OPEN
    )
    resolved_at: Mapped[datetime | None]


class BackgroundSign(Base):
    """When something in the background was last seen at work (ADR 0016): the dispatcher, beat,
    the workers of a queue, the virus scanner, or a regular job at its last good run.

    A row for each of them, for the whole server. So this is not a tenant table.
    """

    __tablename__ = "background_signs"

    name: Mapped[str] = mapped_column(primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Of the scanner: how many days old its signatures are.
    value: Mapped[int | None]


class ApiMinute(Base):
    """What one process of the API did in one minute (ADR 0016). For the whole server, so this is
    not a tenant table."""

    __tablename__ = "api_minutes"

    minute: Mapped[datetime] = mapped_column(primary_key=True)
    # Made at its start.
    process: Mapped[UUID] = mapped_column(primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    requests: Mapped[int] = mapped_column(default=0, server_default="0")
    # Those that ended with an error of ours, and those that somebody had to wait for.
    failed: Mapped[int] = mapped_column(default=0, server_default="0")
    slow: Mapped[int] = mapped_column(default=0, server_default="0")


class Restore(IdMixin, Base):
    """The database was brought back from a backup (ADR 0016). For the whole server, so this is not
    a tenant table.

    Until ``released_at`` nobody sends emails and invitations by themselves.
    """

    __tablename__ = "restores"

    # The name of the backup.
    backup: Mapped[str]
    # Everything that was saved later is lost.
    data_until: Mapped[datetime]
    restored_at: Mapped[datetime] = mapped_column(server_default=func.now())
    released_at: Mapped[datetime | None]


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
        # Sent, and perhaps never handled (ADR 0016).
        Index(
            "ix_outbox_events_dispatched",
            "dispatched_at",
            postgresql_where=text("status = 'dispatched'"),
        ),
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
    # When the dispatcher looks at it next. Each try that does not work moves it.
    available_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # When it should have been sent. It stays, so an old event is seen as old.
    due_at: Mapped[datetime] = mapped_column(server_default=func.now())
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
    """Rows are only ever added. Triggers in the database refuse to change or delete one, and let
    it go only when it is older than 36 months (migration 0036, ADR 0016)."""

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
