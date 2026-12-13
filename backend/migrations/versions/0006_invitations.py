"""Invitations, and optimistic concurrency for staff memberships.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _text_enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=50)


def upgrade() -> None:
    # The default only fills existing rows; the application sets the value for new ones.
    op.add_column(
        "organization_members",
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
    )
    op.alter_column("organization_members", "version", server_default=None)

    op.create_table(
        "user_invitations",
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", _text_enum("role", "customer", "technician", "admin"), nullable=False),
        sa.Column("technician_profile_id", sa.Uuid(), nullable=True),
        sa.Column("customer_account_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            _text_enum(
                "status", "pending_send", "sent", "accepted", "expired", "revoked", "failed"
            ),
            nullable=False,
        ),
        sa.Column("invited_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("clerk_invitation_id", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_class", sa.Text(), nullable=True),
        sa.Column("resend_count", sa.Integer(), nullable=False),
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
            "email = lower(btrim(email))", name=op.f("ck_user_invitations_email_normalized")
        ),
        sa.CheckConstraint(
            "(role = 'technician') = (technician_profile_id IS NOT NULL)"
            " AND (role = 'customer') = (customer_account_id IS NOT NULL)",
            name=op.f("ck_user_invitations_target_matches_role"),
        ),
        sa.CheckConstraint(
            "status <> 'sent' OR (sent_at IS NOT NULL AND expires_at IS NOT NULL)",
            name=op.f("ck_user_invitations_sent_has_times"),
        ),
        sa.CheckConstraint(
            "(status = 'accepted') = (accepted_at IS NOT NULL)",
            name=op.f("ck_user_invitations_accepted_has_time"),
        ),
        sa.CheckConstraint(
            "resend_count >= 0", name=op.f("ck_user_invitations_resend_count_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "technician_profile_id"],
            ["technician_profiles.organization_id", "technician_profiles.id"],
            name="fk_user_invitations_technician_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "customer_account_id"],
            ["customer_accounts.organization_id", "customer_accounts.id"],
            name="fk_user_invitations_customer_account_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_user_invitations_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_invitations_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"],
            ["users.id"],
            name=op.f("fk_user_invitations_invited_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_invitations")),
    )
    op.create_index(
        "uq_user_invitations_open",
        "user_invitations",
        ["organization_id", "email", "role", "technician_profile_id", "customer_account_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("status IN ('pending_send', 'sent')"),
    )
    op.create_index(op.f("ix_user_invitations_email"), "user_invitations", ["email"])
    op.create_index(op.f("ix_user_invitations_user_id"), "user_invitations", ["user_id"])


def downgrade() -> None:
    op.drop_table("user_invitations")
    op.drop_column("organization_members", "version")
