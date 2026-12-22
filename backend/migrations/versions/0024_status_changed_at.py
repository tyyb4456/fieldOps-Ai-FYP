"""When a complaint got its current status (Phase 8, Part A).

The admin's lists of complaints that wait too long sort and filter by it (Doc 09 §25.1). It is
the time of the newest row of the status history, which every status change adds; complaints
before this version get it from there.

Revision ID: 0024
Revises: 0023
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "complaints",
        sa.Column(
            "status_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.execute(
        "UPDATE complaints SET status_changed_at = coalesce("
        "(SELECT max(h.created_at) FROM complaint_status_history h"
        " WHERE h.complaint_id = complaints.id AND h.organization_id = complaints.organization_id),"
        " complaints.created_at)"
    )
    op.create_index(
        "ix_complaints_organization_id_status_status_changed_at",
        "complaints",
        ["organization_id", "status", "status_changed_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_complaints_organization_id_status_status_changed_at", table_name="complaints")
    op.drop_column("complaints", "status_changed_at")
