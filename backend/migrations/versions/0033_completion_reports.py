"""What the customer reads about a finished job (ADR 0015): the table ``completion_reports``.

Jobs from before get no report: nobody chose what their customers may read.

Revision ID: 0033
Revises: 0032
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

_TABLE = "completion_reports"


_LINKS = {
    "complaint_id": "complaints",
    "work_order_id": "work_orders",
    "completion_submission_id": "completion_submissions",
    "approval_request_id": "approval_requests",
}


def _json(name: str) -> sa.Column[object]:
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=False)


def upgrade() -> None:
    op.create_table(
        _TABLE,
        *(sa.Column(column, sa.Uuid(), nullable=False) for column in _LINKS),
        sa.Column("generator", sa.Text(), nullable=False),
        _json("content"),
        _json("choices"),
        _json("evidence_item_ids"),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        *(
            sa.ForeignKeyConstraint(
                ["organization_id", column],
                [f"{target}.organization_id", f"{target}.id"],
                name=f"fk_{_TABLE}_{column}",
            )
            for column, target in _LINKS.items()
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_completion_reports_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_completion_reports")),
        sa.UniqueConstraint("work_order_id", name=op.f("uq_completion_reports_work_order_id")),
    )
    op.create_index(
        op.f("ix_completion_reports_organization_id_complaint_id"),
        _TABLE,
        ["organization_id", "complaint_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table(_TABLE)
