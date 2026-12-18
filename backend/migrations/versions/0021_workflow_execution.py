"""The running of workflows: the checkpointer's schema, leases, and failed tasks (Phase 7, Part A).

The tables in the ``langgraph`` schema belong to LangGraph. ``python -m app.commands
setup-checkpointer`` creates them after this migration, because their indexes are made with
``CREATE INDEX CONCURRENTLY``, which cannot run inside a transaction (ADR 0002).

Revision ID: 0021
Revises: 0020
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

CHECKPOINT_SCHEMA = "langgraph"


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {CHECKPOINT_SCHEMA}")
    # Only the owner, the user that migrates and runs the app, may read checkpoints.
    op.execute(f"REVOKE ALL ON SCHEMA {CHECKPOINT_SCHEMA} FROM PUBLIC")

    op.add_column("workflow_runs", sa.Column("waiting_for", sa.Text(), nullable=True))
    op.add_column(
        "workflow_runs",
        sa.Column("recover_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_unique_constraint(
        op.f("uq_workflow_runs_organization_id_id"), "workflow_runs", ["organization_id", "id"]
    )

    op.create_table(
        "workflow_leases",
        sa.Column("owner", sa.Text(), nullable=True),
        sa.Column("fencing_token", sa.BigInteger(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fencing_token > 0", name=op.f("ck_workflow_leases_fencing_token_positive")
        ),
        sa.CheckConstraint(
            "(owner IS NULL) = (lease_until IS NULL)",
            name=op.f("ck_workflow_leases_lease_is_complete"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "id"],
            ["workflow_runs.organization_id", "workflow_runs.id"],
            name="fk_workflow_leases_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_workflow_leases_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_leases")),
    )
    op.create_index(
        op.f("ix_workflow_leases_lease_until"), "workflow_leases", ["lease_until"], unique=False
    )

    op.create_table(
        "task_failures",
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("task_name", sa.Text(), nullable=False),
        sa.Column("failure_key", sa.Text(), nullable=False),
        sa.Column("reference", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error_class", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "first_failed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_failed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "resolved",
                "ignored",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("attempts > 0", name=op.f("ck_task_failures_attempts_positive")),
        sa.CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL)",
            name=op.f("ck_task_failures_resolved_has_time"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_task_failures_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_failures")),
    )
    op.create_index(
        "uq_task_failures_open_key",
        "task_failures",
        ["failure_key"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        op.f("ix_task_failures_status_last_failed_at"),
        "task_failures",
        ["status", "last_failed_at"],
        unique=False,
    )


def downgrade() -> None:
    """Also deletes every checkpoint, so waiting workflows cannot wake any more."""
    op.drop_index(op.f("ix_task_failures_status_last_failed_at"), table_name="task_failures")
    op.drop_index("uq_task_failures_open_key", table_name="task_failures")
    op.drop_table("task_failures")
    op.drop_index(op.f("ix_workflow_leases_lease_until"), table_name="workflow_leases")
    op.drop_table("workflow_leases")
    op.drop_constraint(op.f("uq_workflow_runs_organization_id_id"), "workflow_runs", type_="unique")
    op.drop_column("workflow_runs", "recover_count")
    op.drop_column("workflow_runs", "waiting_for")
    op.execute(f"DROP SCHEMA IF EXISTS {CHECKPOINT_SCHEMA} CASCADE")
