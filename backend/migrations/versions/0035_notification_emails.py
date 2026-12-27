"""Emails about notifications (ADR 0015, Part D): their delivery, the switch of each person, and
the two reminders.

What happened before this migration sends no email.

Revision ID: 0035
Revises: 0034
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

_TABLE = "notification_emails"
_TYPE = "ck_notifications_type"

_REMINDERS = ("question_reminder", "confirmation_reminder")
_OLD_TYPES = (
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


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _allow_types(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(_TYPE), "notifications", type_="check")
    op.create_check_constraint(op.f(_TYPE), "notifications", f"type IN ({_in(values)})")


def _time(name: str, *, nullable: bool = True, now: str | None = None) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text(now) if now else None,
        nullable=nullable,
    )


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("emails_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    end = _OLD_TYPES.index("work_finished") + 1
    _allow_types((*_OLD_TYPES[:end], *_REMINDERS, *_OLD_TYPES[end:]))
    op.create_unique_constraint(
        op.f("uq_notifications_organization_id_id"), "notifications", ["organization_id", "id"]
    )
    op.create_table(
        _TABLE,
        sa.Column("notification_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "sent",
                "failed",
                "skipped",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("send_number", sa.Integer(), nullable=False),
        _time("requested_at", nullable=False, now="now()"),
        _time("unclear_since"),
        sa.Column("provider_message_id", sa.Text(), nullable=True),
        _time("sent_at"),
        sa.Column("claimed_by", sa.Text(), nullable=True),
        _time("claimed_until"),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        _time("created_at", nullable=False, now="now()"),
        _time("updated_at", nullable=False, now="now()"),
        sa.CheckConstraint(
            "(claimed_by IS NULL) = (claimed_until IS NULL)",
            name=op.f(f"ck_{_TABLE}_claim_is_complete"),
        ),
        sa.CheckConstraint(
            "(status = 'sent') = (sent_at IS NOT NULL)", name=op.f(f"ck_{_TABLE}_sent_has_time")
        ),
        sa.CheckConstraint(
            "(status IN ('failed', 'skipped')) = (reason IS NOT NULL)",
            name=op.f(f"ck_{_TABLE}_end_has_reason"),
        ),
        sa.CheckConstraint("send_number >= 0", name=op.f(f"ck_{_TABLE}_send_number_not_negative")),
        sa.ForeignKeyConstraint(
            ["organization_id", "notification_id"],
            ["notifications.organization_id", "notifications.id"],
            name=f"fk_{_TABLE}_notification_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f(f"fk_{_TABLE}_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{_TABLE}")),
        sa.UniqueConstraint("notification_id", name=op.f(f"uq_{_TABLE}_notification_id")),
    )
    op.create_index(
        f"ix_{_TABLE}_pending",
        _TABLE,
        ["updated_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        f"ix_{_TABLE}_failed",
        _TABLE,
        ["organization_id", "updated_at", "id"],
        postgresql_where=sa.text("status = 'failed'"),
    )


def downgrade() -> None:
    """The older app does not know the reminders, and has no job for the events of emails."""
    op.drop_table(_TABLE)
    op.drop_constraint(op.f("uq_notifications_organization_id_id"), "notifications", type_="unique")
    op.execute("DELETE FROM outbox_events WHERE event_type = 'EmailRequested'")
    op.execute(
        "DELETE FROM notifications WHERE type IN ('question_reminder', 'confirmation_reminder')"
    )
    _allow_types(_OLD_TYPES)
    op.drop_column("users", "emails_enabled")
