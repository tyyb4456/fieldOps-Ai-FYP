"""How long data is kept, and deleting on request (ADR 0016).

- ``complaints.content_deleted_at``: since when its words and files are gone.
- ``audit_reasons``: what people type as a reason. An audit entry cannot be deleted for 36 months,
  so words of people are no longer in it. Entries from before keep theirs.
- ``erasures``: who has asked for the deletion of what, only with IDs.
- ``retention_switch`` and ``retention_days``: whether old data is really deleted, and how much was
  due on each day.

Revision ID: 0040
Revises: 0039
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("complaints", sa.Column("content_deleted_at", _TIME, nullable=True))
    op.create_table(
        "audit_reasons",
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", _TIME, server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_audit_reasons_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_reasons")),
    )
    op.create_index(op.f("ix_audit_reasons_created_at"), "audit_reasons", ["created_at"])
    op.create_table(
        "erasures",
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("requested_at", _TIME, nullable=False),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("clerk_user_id", sa.Text(), nullable=True),
        sa.Column(
            "clerk_invitation_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("provider_done_at", _TIME, nullable=True),
        sa.Column("created_at", _TIME, server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("kind IN ('person', 'customer')", name=op.f("ck_erasures_kind")),
        sa.CheckConstraint(
            "provider_done_at IS NULL OR finished_at IS NOT NULL",
            name=op.f("ck_erasures_ours_goes_first"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_erasures_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_erasures")),
    )
    op.create_index(
        "ix_erasures_open",
        "erasures",
        ["requested_at"],
        postgresql_where=sa.text("provider_done_at IS NULL"),
    )
    op.create_index(
        op.f("ix_erasures_organization_id_record_id"), "erasures", ["organization_id", "record_id"]
    )
    op.create_table(
        "retention_switch",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_on", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("changed_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.Column("looked_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.Column("stopped", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_retention_switch")),
    )
    op.create_table(
        "retention_days",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("due", sa.Integer(), nullable=False),
        sa.Column("deleted", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_fine", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint(
            "due >= 0 AND deleted >= 0", name=op.f("ck_retention_days_numbers_not_negative")
        ),
        sa.PrimaryKeyConstraint("kind", "day", name=op.f("pk_retention_days")),
    )


def downgrade() -> None:
    op.drop_table("retention_days")
    op.drop_table("retention_switch")
    op.drop_table("erasures")
    # The reasons go with it: the older app looks for them in the entry, which cannot be changed.
    op.drop_table("audit_reasons")
    op.drop_column("complaints", "content_deleted_at")
