"""Photos and files: the original name, whose side a file is from, and what uses it.

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

_TABLE = "evidence_items"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("original_file_name", sa.Text(), nullable=True))
    op.add_column(_TABLE, sa.Column("submitted_role", sa.String(length=50), nullable=True))
    op.add_column(_TABLE, sa.Column("used_for", sa.String(length=50), nullable=True))
    op.add_column(_TABLE, sa.Column("used_by_id", sa.Uuid(), nullable=True))
    # Nothing could upload a file before this revision. Rows from elsewhere get a plain name,
    # and the side follows from the job: only a technician's file has one.
    op.execute(
        """
        UPDATE evidence_items SET
            original_file_name = 'file',
            submitted_role = CASE WHEN work_order_id IS NULL THEN 'customer' ELSE 'technician' END
        """
    )
    op.alter_column(_TABLE, "original_file_name", nullable=False)
    op.alter_column(_TABLE, "submitted_role", nullable=False)

    op.create_check_constraint(
        op.f("ck_evidence_items_submitted_role"),
        _TABLE,
        "submitted_role IN ('customer', 'technician', 'admin')",
    )
    op.create_check_constraint(
        op.f("ck_evidence_items_used_for"),
        _TABLE,
        "used_for IN ('complaint', 'job', 'note', 'answer', 'not_fixed', 'reopen', 'report')",
    )
    op.create_check_constraint(
        op.f("ck_evidence_items_file_name_length"),
        _TABLE,
        "char_length(original_file_name) BETWEEN 1 AND 200",
    )
    op.create_check_constraint(
        op.f("ck_evidence_items_use_is_complete"),
        _TABLE,
        "(used_for IS NULL) = (used_by_id IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_evidence_items_technician_file_has_work_order"),
        _TABLE,
        "submitted_role <> 'technician' OR work_order_id IS NOT NULL",
    )
    op.create_index(
        op.f("ix_evidence_items_organization_id_submitted_by_user_id_created_at"),
        _TABLE,
        ["organization_id", "submitted_by_user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_items_unused",
        _TABLE,
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("used_for IS NULL OR status <> 'available'"),
    )


def downgrade() -> None:
    op.drop_index("ix_evidence_items_unused", table_name=_TABLE)
    op.drop_index(
        op.f("ix_evidence_items_organization_id_submitted_by_user_id_created_at"),
        table_name=_TABLE,
    )
    for name in (
        "technician_file_has_work_order",
        "use_is_complete",
        "file_name_length",
        "used_for",
        "submitted_role",
    ):
        op.drop_constraint(op.f(f"ck_evidence_items_{name}"), _TABLE, type_="check")
    op.drop_column(_TABLE, "used_by_id")
    op.drop_column(_TABLE, "used_for")
    op.drop_column(_TABLE, "submitted_role")
    op.drop_column(_TABLE, "original_file_name")
