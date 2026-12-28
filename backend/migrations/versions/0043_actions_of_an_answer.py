"""The index for deleting answers (ADR 0016).

Each answer that goes asks whether something that was prepared points to it.

Revision ID: 0043
Revises: 0042
"""

from migrations.steps import create_index, drop_index

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

_NAME = "ix_prepared_actions_run_id"


def upgrade() -> None:
    create_index(_NAME, "prepared_actions", ["run_id"])


def downgrade() -> None:
    drop_index(_NAME)
