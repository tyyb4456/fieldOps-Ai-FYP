"""The index for deleting what the assistant has prepared (ADR 0016).

Each prepared action that goes asks whether a card points to it. Without the index this reads all
messages.

Revision ID: 0042
Revises: 0041
"""

from migrations.steps import create_index, drop_index

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

_NAME = "ix_messages_prepared_action_id"


def upgrade() -> None:
    create_index(_NAME, "messages", ["prepared_action_id"], where="prepared_action_id IS NOT NULL")


def downgrade() -> None:
    drop_index(_NAME)
