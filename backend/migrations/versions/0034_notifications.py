"""What people hear of in the app (ADR 0015): the table ``notifications``.

It has no text, and nothing about emails. What happened before this migration notifies nobody.

Revision ID: 0034
Revises: 0033
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

_TABLE = "notifications"

_TYPES = (
    "complaint_accepted",
    "complaint_not_accepted",
    "question_asked",
    "technician_assigned",
    "work_started",
    "work_finished",
    "complaint_closed",
    "complaint_cancelled",
    "cancellation_refused",
    "reopening_refused",
    "job_assigned",
    "job_cancelled",
    "job_taken_away",
    "report_returned",
    "report_incomplete",
    "complaint_reported",
    "technician_needed",
    "report_submitted",
    "cancellation_requested",
    "complaint_reopened",
    "job_blocked",
    "complaint_completed",
)

_LINKS = {
    "complaint_id": "complaints",
    "work_order_id": "work_orders",
    "approval_request_id": "approval_requests",
}


def _choice(name: str, values: tuple[str, ...]) -> sa.Column[str]:
    return sa.Column(
        name,
        sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=50),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("recipient_user_id", sa.Uuid(), nullable=False),
        _choice("role", ("customer", "technician", "admin")),
        _choice("type", _TYPES),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("work_order_id", sa.Uuid(), nullable=True),
        sa.Column("approval_request_id", sa.Uuid(), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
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
            ["organization_id"], ["organizations.id"], name=op.f(f"fk_{_TABLE}_organization_id")
        ),
        sa.ForeignKeyConstraint(
            ["recipient_user_id"], ["users.id"], name=op.f(f"fk_{_TABLE}_recipient_user_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{_TABLE}")),
        sa.UniqueConstraint(
            "recipient_user_id",
            "type",
            "source_id",
            name=op.f(f"uq_{_TABLE}_recipient_user_id_type_source_id"),
        ),
    )
    op.create_index(
        op.f(f"ix_{_TABLE}_organization_id_recipient_user_id_created_at_id"),
        _TABLE,
        ["organization_id", "recipient_user_id", "created_at", "id"],
    )
    op.create_index(
        f"ix_{_TABLE}_unread",
        _TABLE,
        ["organization_id", "recipient_user_id"],
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_index(op.f(f"ix_{_TABLE}_created_at"), _TABLE, ["created_at"])


def downgrade() -> None:
    op.drop_table(_TABLE)
