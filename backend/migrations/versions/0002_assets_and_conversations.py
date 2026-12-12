"""Assets, conversations, and messages.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assets",
        sa.Column("customer_account_id", sa.Uuid(), nullable=False),
        sa.Column("external_ref", sa.Text(), nullable=True),
        sa.Column("manufacturer", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("serial_number", sa.Text(), nullable=True),
        sa.Column("site_address", sa.Text(), nullable=True),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "retired",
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
            ["organization_id", "customer_account_id"],
            ["customer_accounts.organization_id", "customer_accounts.id"],
            name="fk_assets_customer_account_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_assets_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assets")),
        sa.UniqueConstraint(
            "organization_id", "external_ref", name=op.f("uq_assets_organization_id_external_ref")
        ),
        sa.UniqueConstraint("organization_id", "id", name=op.f("uq_assets_organization_id_id")),
    )
    op.create_index(
        op.f("ix_assets_organization_id_customer_account_id"),
        "assets",
        ["organization_id", "customer_account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_assets_organization_id_manufacturer_serial_number"),
        "assets",
        ["organization_id", "manufacturer", "serial_number"],
        unique=False,
    )
    op.create_table(
        "conversations",
        sa.Column(
            "scope",
            sa.Enum(
                "general",
                "complaint",
                "work_order",
                "knowledge",
                name="scope",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "purpose",
            sa.Enum(
                "intake",
                "support",
                "review",
                "assignment_review",
                "technician_work",
                name="purpose",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column(
            "role_context",
            sa.Enum(
                "customer",
                "technician",
                "admin",
                name="role_context",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("customer_account_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "closed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("linked_complaint_id", sa.Uuid(), nullable=True),
        sa.Column("linked_work_order_id", sa.Uuid(), nullable=True),
        sa.Column("linked_asset_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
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
        sa.CheckConstraint(
            "scope <> 'work_order' OR linked_work_order_id IS NOT NULL",
            name=op.f("ck_conversations_work_order_scope_has_link"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f("fk_conversations_created_by_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "customer_account_id"],
            ["customer_accounts.organization_id", "customer_accounts.id"],
            name="fk_conversations_customer_account_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "linked_asset_id"],
            ["assets.organization_id", "assets.id"],
            name="fk_conversations_linked_asset_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_conversations_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_conversations_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_conversations_organization_id_created_by_user_id_updated_at"),
        "conversations",
        ["organization_id", "created_by_user_id", "updated_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_conversations_organization_id_linked_complaint_id"),
        "conversations",
        ["organization_id", "linked_complaint_id"],
        unique=False,
    )
    op.create_index(
        "uq_conversations_active_complaint",
        "conversations",
        ["organization_id", "created_by_user_id", "linked_complaint_id"],
        unique=True,
        postgresql_where=sa.text(
            "scope = 'complaint' AND status = 'active' AND linked_complaint_id IS NOT NULL"
        ),
    )
    op.create_index(
        "uq_conversations_active_work_order",
        "conversations",
        ["organization_id", "created_by_user_id", "linked_work_order_id"],
        unique=True,
        postgresql_where=sa.text("scope = 'work_order' AND status = 'active'"),
    )
    op.create_table(
        "messages",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "message_type",
            sa.Enum(
                "user",
                "assistant",
                name="message_type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("sender_user_id", sa.Uuid(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("structured_content", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(message_type = 'user') = (sender_user_id IS NOT NULL)",
            name=op.f("ck_messages_user_message_has_sender"),
        ),
        sa.CheckConstraint("sequence > 0", name=op.f("ck_messages_sequence_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "conversation_id"],
            ["conversations.organization_id", "conversations.id"],
            name="fk_messages_conversation_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_messages_organization_id")
        ),
        sa.ForeignKeyConstraint(
            ["sender_user_id"], ["users.id"], name=op.f("fk_messages_sender_user_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
        sa.UniqueConstraint(
            "conversation_id", "sequence", name=op.f("uq_messages_conversation_id_sequence")
        ),
    )


def downgrade() -> None:
    op.drop_table("messages")
    op.drop_table("conversations")
    op.drop_table("assets")
