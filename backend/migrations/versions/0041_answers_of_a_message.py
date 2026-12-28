"""The index for deleting messages (ADR 0016).

Each message that goes asks whether an answer points to it. Without the index this reads all
answers: 0.4 seconds for one old chat, and 3.5 hours for the old chats of a large company.

Revision ID: 0041
Revises: 0040
"""

from migrations.steps import create_index, drop_index

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

_NAME = "ix_agent_runs_user_message_id"


def upgrade() -> None:
    create_index(_NAME, "agent_runs", ["user_message_id"])


def downgrade() -> None:
    drop_index(_NAME)
