"""When the checkpoints of an ended run were deleted (Phase 7, Part D).

An hourly job deletes the checkpoints of runs that were completed or cancelled more than 30
days ago (ADR 0011, recommendation 16), and notes it here so it never looks at the run again.
Failed runs keep theirs, because ``workflows recover`` needs them.

Failed runs before this version had no ``finished_at``; they get the time of their last change.

Revision ID: 0023
Revises: 0022
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workflow_runs",
        sa.Column("checkpoints_deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_workflow_runs_with_checkpoints",
        "workflow_runs",
        ["finished_at"],
        postgresql_where=sa.text(
            "execution_status IN ('completed', 'cancelled') AND checkpoints_deleted_at IS NULL"
        ),
    )
    op.execute(
        "UPDATE workflow_runs SET finished_at = updated_at"
        " WHERE execution_status = 'failed' AND finished_at IS NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_runs_with_checkpoints", table_name="workflow_runs")
    op.drop_column("workflow_runs", "checkpoints_deleted_at")
