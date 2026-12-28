"""The index for events that were sent and never handled (ADR 0016).

Redis can lose its messages, and after a restore it is empty. A regular job looks for such events
every ten minutes. ``outbox_events`` is one of the largest tables, so the index is built while
people work with it.

Revision ID: 0039
Revises: 0038
"""

from migrations.steps import create_index, drop_index

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

_NAME = "ix_outbox_events_dispatched"


def upgrade() -> None:
    create_index(_NAME, "outbox_events", ["dispatched_at"], where="status = 'dispatched'")


def downgrade() -> None:
    drop_index(_NAME)
