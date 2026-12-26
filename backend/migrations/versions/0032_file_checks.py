"""The virus scan of photos and files (ADR 0015): the states ``checking`` and ``refused``.

PDFs from before were never scanned, so they wait for their scan now. Nothing is deleted.

Revision ID: 0032
Revises: 0031
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

_TABLE = "evidence_items"
_STATUS = "ck_evidence_items_status"
_OLD = ("pending", "available", "rejected")
_NEW = ("pending", "checking", "available", "refused", "rejected")


def _allow(values: tuple[str, ...]) -> None:
    op.create_check_constraint(
        op.f(_STATUS), _TABLE, f"status IN ({', '.join(f"'{value}'" for value in values)})"
    )


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("refusal", sa.String(length=50), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column("check_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(_TABLE, sa.Column("last_check_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f(_STATUS), _TABLE, type_="check")
    _allow(_NEW)
    op.create_check_constraint(
        op.f("ck_evidence_items_refusal"), _TABLE, "refusal IN ('virus', 'file_missing')"
    )
    op.create_check_constraint(
        op.f("ck_evidence_items_refused_has_refusal"),
        _TABLE,
        "status <> 'refused' OR refusal IS NOT NULL",
    )
    # The regular job asks for their scan.
    op.execute(
        "UPDATE evidence_items SET status = 'checking'"
        " WHERE status = 'available' AND evidence_type <> 'photo'"
    )


def downgrade() -> None:
    """The older app has no scan. It shows what waits for one, as it did before, and its cleanup
    deletes the rows of refused files, whose content is gone already."""
    op.drop_constraint(op.f("ck_evidence_items_refused_has_refusal"), _TABLE, type_="check")
    op.drop_constraint(op.f("ck_evidence_items_refusal"), _TABLE, type_="check")
    op.execute("UPDATE evidence_items SET status = 'available' WHERE status = 'checking'")
    op.execute("UPDATE evidence_items SET status = 'rejected' WHERE status = 'refused'")
    op.drop_constraint(op.f(_STATUS), _TABLE, type_="check")
    _allow(_OLD)
    op.drop_column(_TABLE, "last_check_at")
    op.drop_column(_TABLE, "check_attempts")
    op.drop_column(_TABLE, "refusal")
