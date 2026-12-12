"""Complaints and status history.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "complaints",
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column("customer_account_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column(
            "symptoms",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending_admin_review",
                "awaiting_customer_info",
                "rejected",
                "approved",
                "investigation_in_progress",
                "pending_assignment_approval",
                "assigned",
                "in_progress",
                "awaiting_completion_details",
                "pending_report_review",
                "awaiting_customer_confirmation",
                "completed",
                "cancelled",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f("fk_complaints_created_by_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "asset_id"],
            ["assets.organization_id", "assets.id"],
            name="fk_complaints_asset_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "conversation_id"],
            ["conversations.organization_id", "conversations.id"],
            name="fk_complaints_conversation_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "customer_account_id"],
            ["customer_accounts.organization_id", "customer_accounts.id"],
            name="fk_complaints_customer_account_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_complaints_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_complaints")),
        sa.UniqueConstraint("conversation_id", name=op.f("uq_complaints_conversation_id")),
        sa.UniqueConstraint("organization_id", "id", name=op.f("uq_complaints_organization_id_id")),
        sa.UniqueConstraint(
            "organization_id", "reference", name=op.f("uq_complaints_organization_id_reference")
        ),
    )
    op.create_index(
        op.f("ix_complaints_organization_id_asset_id"),
        "complaints",
        ["organization_id", "asset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_complaints_organization_id_customer_account_id_created_at"),
        "complaints",
        ["organization_id", "customer_account_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_complaints_organization_id_status_created_at"),
        "complaints",
        ["organization_id", "status", "created_at"],
        unique=False,
    )
    op.create_table(
        "complaint_status_history",
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column(
            "previous_status",
            sa.Enum(
                "pending_admin_review",
                "awaiting_customer_info",
                "rejected",
                "approved",
                "investigation_in_progress",
                "pending_assignment_approval",
                "assigned",
                "in_progress",
                "awaiting_completion_details",
                "pending_report_review",
                "awaiting_customer_confirmation",
                "completed",
                "cancelled",
                name="previous_status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column(
            "new_status",
            sa.Enum(
                "pending_admin_review",
                "awaiting_customer_info",
                "rejected",
                "approved",
                "investigation_in_progress",
                "pending_assignment_approval",
                "assigned",
                "in_progress",
                "awaiting_completion_details",
                "pending_report_review",
                "awaiting_customer_confirmation",
                "completed",
                "cancelled",
                name="new_status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "actor_type",
            sa.Enum(
                "user",
                "system",
                "workflow",
                name="actor_type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(actor_type = 'user') = (actor_id IS NOT NULL)",
            name=op.f("ck_complaint_status_history_user_actor_has_id"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["users.id"], name=op.f("fk_complaint_status_history_actor_id")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_complaint_status_history_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_complaint_status_history_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_complaint_status_history")),
    )
    op.create_index(
        op.f("ix_complaint_status_history_complaint_id_created_at"),
        "complaint_status_history",
        ["complaint_id", "created_at"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_conversations_linked_complaint_id"),
        "conversations",
        "complaints",
        ["organization_id", "linked_complaint_id"],
        ["organization_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_conversations_linked_complaint_id"), "conversations", type_="foreignkey"
    )
    op.drop_table("complaint_status_history")
    op.drop_table("complaints")
