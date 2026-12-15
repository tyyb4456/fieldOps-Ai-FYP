"""Runs: each try to answer a message, its events for the stream, and the tools that it used.

Revision ID: 0016
Revises: 0015
"""

from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

_ACTIVE = "status IN ('queued', 'running')"


def _values(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=50)


def _time(name: str, *, nullable: bool = True, default: str | None = None) -> sa.Column[Any]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=None if default is None else sa.text(default),
        nullable=nullable,
    )


def _tenant_table(name: str, *items: sa.Column[Any] | sa.Constraint) -> None:
    op.create_table(
        name,
        *items,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        _time("created_at", nullable=False, default="clock_timestamp()"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f(f"fk_{name}_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
    )


def _link(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["organization_id", column],
        [f"{target}.organization_id", f"{target}.id"],
        name=f"fk_{table}_{column}",
    )


def upgrade() -> None:
    # A link between two tables always includes the organization, so this pair must be unique.
    op.create_unique_constraint(
        op.f("uq_messages_organization_id_id"), "messages", ["organization_id", "id"]
    )

    _tenant_table(
        "agent_runs",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("user_message_id", sa.Uuid(), nullable=False),
        sa.Column("answer_message_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("responder", sa.Text(), nullable=False),
        sa.Column(
            "status",
            _values(
                "status", "queued", "running", "completed", "cancelled", "failed", "interrupted"
            ),
            nullable=False,
        ),
        sa.Column(
            "error_code",
            _values("error_code", "ANSWER_FAILED", "ANSWER_TOO_LONG", "ANSWER_INTERRUPTED"),
            nullable=True,
        ),
        sa.Column("event_count", sa.Integer(), nullable=False),
        _time("heartbeat_at", nullable=False, default="now()"),
        _time("started_at"),
        _time("finished_at"),
        _time("events_deleted_at"),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.CheckConstraint(
            f"({_ACTIVE}) = (finished_at IS NULL)", name=op.f("ck_agent_runs_ended_run_has_time")
        ),
        sa.CheckConstraint(
            "(status IN ('failed', 'interrupted')) = (error_code IS NOT NULL)",
            name=op.f("ck_agent_runs_broken_run_has_error"),
        ),
        sa.CheckConstraint("event_count >= 0", name=op.f("ck_agent_runs_event_count_not_negative")),
        _link("agent_runs", "conversation_id", "conversations"),
        _link("agent_runs", "user_message_id", "messages"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f("fk_agent_runs_created_by_user_id")
        ),
        sa.UniqueConstraint("organization_id", "id", name=op.f("uq_agent_runs_organization_id_id")),
        sa.UniqueConstraint("answer_message_id", name=op.f("uq_agent_runs_answer_message_id")),
    )
    op.create_index(
        "uq_agent_runs_active",
        "agent_runs",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE),
    )
    for columns in (
        ["organization_id", "conversation_id", "created_at"],
        ["organization_id", "created_by_user_id", "created_at"],
    ):
        op.create_index(op.f(f"ix_agent_runs_{'_'.join(columns)}"), "agent_runs", columns)
    op.create_index(
        "ix_agent_runs_with_events",
        "agent_runs",
        ["finished_at"],
        postgresql_where=sa.text("finished_at IS NOT NULL AND events_deleted_at IS NULL"),
    )

    _tenant_table(
        "agent_run_events",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "event_type",
            _values(
                "event_type",
                "message_started",
                "text_delta",
                "tool_call_started",
                "tool_result",
                "confirmation_required",
                "operation_confirmed",
                "operation_failed",
                "approval_pending",
                "workflow_status",
                "agent_status",
                "message_completed",
                "card_posted",
                "stream_error",
            ),
            nullable=False,
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("sequence > 0", name=op.f("ck_agent_run_events_sequence_positive")),
        _link("agent_run_events", "run_id", "agent_runs"),
        sa.UniqueConstraint("run_id", "sequence", name=op.f("uq_agent_run_events_run_id_sequence")),
    )
    op.create_index(
        "uq_agent_run_events_last",
        "agent_run_events",
        ["run_id"],
        unique=True,
        postgresql_where=sa.text("event_type IN ('message_completed', 'stream_error')"),
    )

    _tenant_table(
        "tool_executions",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("arguments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            _values("status", "running", "succeeded", "failed", "cancelled"),
            nullable=False,
        ),
        sa.Column("error_code", sa.Text(), nullable=True),
        _time("finished_at"),
        sa.CheckConstraint(
            "(status = 'running') = (finished_at IS NULL)",
            name=op.f("ck_tool_executions_ended_tool_has_time"),
        ),
        _link("tool_executions", "run_id", "agent_runs"),
    )
    op.create_index(
        op.f("ix_tool_executions_organization_id_run_id"),
        "tool_executions",
        ["organization_id", "run_id"],
    )

    op.add_column("messages", sa.Column("run_id", sa.Uuid(), nullable=True))
    op.add_column("messages", sa.Column("outcome", sa.String(length=50), nullable=True))
    op.create_check_constraint(
        op.f("ck_messages_outcome"),
        "messages",
        "outcome IN ('completed', 'cancelled', 'failed', 'interrupted')",
    )
    op.create_check_constraint(
        op.f("ck_messages_only_answers_have_a_run"),
        "messages",
        "run_id IS NULL OR message_type = 'assistant'",
    )
    op.create_check_constraint(
        op.f("ck_messages_answer_has_outcome"), "messages", "(run_id IS NULL) = (outcome IS NULL)"
    )
    op.create_unique_constraint(op.f("uq_messages_run_id"), "messages", ["run_id"])
    op.create_foreign_key(
        "fk_messages_run_id",
        "messages",
        "agent_runs",
        ["organization_id", "run_id"],
        ["organization_id", "id"],
    )


def downgrade() -> None:
    """The messages stay. Only how each answer ended is lost."""
    op.drop_constraint("fk_messages_run_id", "messages", type_="foreignkey")
    op.drop_constraint(op.f("uq_messages_run_id"), "messages", type_="unique")
    for name in ("answer_has_outcome", "only_answers_have_a_run", "outcome"):
        op.drop_constraint(op.f(f"ck_messages_{name}"), "messages", type_="check")
    op.drop_column("messages", "outcome")
    op.drop_column("messages", "run_id")
    op.drop_table("tool_executions")
    op.drop_table("agent_run_events")
    op.drop_table("agent_runs")
    op.drop_constraint(op.f("uq_messages_organization_id_id"), "messages", type_="unique")
