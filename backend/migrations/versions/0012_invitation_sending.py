"""Only one worker at a time sends an invitation.

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_invitations", sa.Column("claimed_by", sa.Text(), nullable=True))
    op.add_column(
        "user_invitations",
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_user_invitations_claim_is_complete"),
        "user_invitations",
        "(claimed_by IS NULL) = (claimed_until IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_user_invitations_claim_is_complete"), "user_invitations", type_="check"
    )
    op.drop_column("user_invitations", "claimed_until")
    op.drop_column("user_invitations", "claimed_by")
