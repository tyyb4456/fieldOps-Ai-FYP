"""Closing the loop: notes on complaints, and finding questions that are past their time.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "complaint_notes",
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("author_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "author_role",
            sa.Enum(
                "customer",
                "technician",
                "admin",
                name="author_role",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("evidence_item_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["author_user_id"], ["users.id"], name=op.f("fk_complaint_notes_author_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_complaint_notes_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_complaint_notes_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_complaint_notes")),
    )
    op.create_index(
        op.f("ix_complaint_notes_complaint_id_created_at"),
        "complaint_notes",
        ["complaint_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_information_requests_open_due",
        "information_requests",
        ["due_at", "id"],
        unique=False,
        postgresql_where=sa.text("status = 'open' AND due_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_information_requests_open_due",
        table_name="information_requests",
        postgresql_where=sa.text("status = 'open' AND due_at IS NOT NULL"),
    )
    op.drop_index(op.f("ix_complaint_notes_complaint_id_created_at"), table_name="complaint_notes")
    op.drop_table("complaint_notes")
