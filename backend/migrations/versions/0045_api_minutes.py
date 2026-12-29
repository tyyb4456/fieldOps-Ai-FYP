"""How the API works, minute by minute (ADR 0016): for the alerts about errors and a slow app.

Each process of the API adds its numbers to a row of its own every ten seconds. The rows are deleted
after a day.

Revision ID: 0045
Revises: 0044
"""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "api_minutes",
        sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
        sa.Column("process", sa.Uuid(), nullable=False),
        sa.Column(
            "seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("requests", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("slow", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("minute", "process", name=op.f("pk_api_minutes")),
    )


def downgrade() -> None:
    op.drop_table("api_minutes")
