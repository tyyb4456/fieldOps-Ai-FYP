"""The index for the list of all complaints, the newest first (ADR 0016).

Without it, PostgreSQL read every complaint of the organization to show 25 of them.

Revision ID: 0044
Revises: 0043
"""

from migrations.steps import create_index, drop_index

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

_NAME = "ix_complaints_organization_id_created_at_id"


def upgrade() -> None:
    create_index(_NAME, "complaints", ["organization_id", "created_at", "id"])


def downgrade() -> None:
    drop_index(_NAME)
