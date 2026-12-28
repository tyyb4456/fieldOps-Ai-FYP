"""The state of the background work (ADR 0016): signs of life, and since when an event is due.

``due_at`` never moves, and ``available_at`` moves with each try. So an event that nobody can send
for hours is seen as old. Of an event that waits already, only the next try is known.

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "background_signs",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("value", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_background_signs")),
    )
    op.add_column(
        "outbox_events",
        sa.Column(
            "due_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    # Only these are ever looked at, and they are few.
    op.execute("UPDATE outbox_events SET due_at = available_at WHERE status = 'pending'")
    op.create_index(
        "ix_workflow_runs_open",
        "workflow_runs",
        ["execution_status", "updated_at"],
        postgresql_where=sa.text(
            "execution_status IN ('pending', 'running', 'waiting_for_human',"
            " 'waiting_for_external_input', 'failed')"
        ),
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_runs_open", table_name="workflow_runs")
    op.drop_column("outbox_events", "due_at")
    op.drop_table("background_signs")
