"""Why a technician cannot go on, and the parts that they used (ADR 0013, Part B).

Revision ID: 0027
Revises: 0026
"""

from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

_TABLE = "work_order_blockers"
_UPDATES = "work_order_updates"
_OLD_TYPES = ("observation", "measurement", "work_performed", "note")


def _text_enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=50)


def _time(name: str) -> sa.Column[datetime]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _allow_types(*types: str) -> None:
    name = op.f(f"ck_{_UPDATES}_update_type")
    op.drop_constraint(name, _UPDATES, type_="check")
    op.create_check_constraint(
        name, _UPDATES, f"update_type IN ({', '.join(f"'{one}'" for one in types)})"
    )


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("work_order_id", sa.Uuid(), nullable=False),
        sa.Column(
            "reason",
            _text_enum(
                "reason",
                "part_missing",
                "tool_missing",
                "no_access",
                "not_safe",
                "help_needed",
                "other",
            ),
            nullable=False,
        ),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("reported_by_user_id", sa.Uuid(), nullable=False),
        _time("ended_at"),
        sa.Column("ended_by_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "ended_how",
            _text_enum("ended_how", "by_technician", "released", "reported", "cancelled"),
            nullable=True,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(ended_at IS NULL) = (ended_how IS NULL)", name=op.f(f"ck_{_TABLE}_end_is_complete")
        ),
        sa.CheckConstraint(
            "ended_by_user_id IS NULL OR ended_at IS NOT NULL",
            name=op.f(f"ck_{_TABLE}_only_ended_has_ender"),
        ),
        sa.CheckConstraint(
            "ended_how <> 'by_technician' OR ended_by_user_id IS NOT NULL",
            name=op.f(f"ck_{_TABLE}_technician_is_known"),
        ),
        sa.ForeignKeyConstraint(
            ["reported_by_user_id"], ["users.id"], name=op.f(f"fk_{_TABLE}_reported_by_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["ended_by_user_id"], ["users.id"], name=op.f(f"fk_{_TABLE}_ended_by_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name=f"fk_{_TABLE}_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f(f"fk_{_TABLE}_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{_TABLE}")),
    )
    op.create_index(
        "uq_work_order_blockers_open",
        _TABLE,
        ["work_order_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_index(
        op.f(f"ix_{_TABLE}_work_order_id_created_at"),
        _TABLE,
        ["work_order_id", "created_at"],
        unique=False,
    )
    _allow_types(*_OLD_TYPES, "part_used")


def downgrade() -> None:
    """The blockers are lost. The parts stay as notes, so no text of a technician is lost."""
    op.execute(f"UPDATE {_UPDATES} SET update_type = 'note' WHERE update_type = 'part_used'")  # noqa: S608
    _allow_types(*_OLD_TYPES)
    op.drop_index(op.f(f"ix_{_TABLE}_work_order_id_created_at"), table_name=_TABLE)
    op.drop_index(
        "uq_work_order_blockers_open",
        table_name=_TABLE,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.drop_table(_TABLE)
