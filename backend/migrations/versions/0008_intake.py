"""Complaint intake: information requests, severity and priority, closing, reference numbers.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

COMPLAINT_CHECKS = {
    "completed_by_someone": "(completed_at IS NULL) = (closed_by IS NULL)",
    "cancelled_has_reason": "(cancelled_at IS NULL) = (cancel_reason_code IS NULL)",
    "relation_is_complete": "(related_complaint_id IS NULL) = (relation_kind IS NULL)",
    "not_related_to_itself": "related_complaint_id <> id",
    "reopen_count_not_negative": "reopen_count >= 0",
}


def _text_enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=50)


def _start_counter(prefix: str, table: str) -> None:
    """New numbers continue after the references that already exist."""
    op.execute(
        sa.text(
            f"""
            INSERT INTO reference_counters (id, organization_id, prefix, last_number)
            SELECT gen_random_uuid(), organization_id, '{prefix}',
                   max(substring(reference FROM '[0-9]+$')::integer)
            FROM {table}
            WHERE reference ~ '^{prefix}-[0-9]{{1,9}}$'
            GROUP BY organization_id
            """  # noqa: S608 - constants from this file
        )
    )


def upgrade() -> None:
    op.create_table(
        "reference_counters",
        sa.Column("prefix", sa.Text(), nullable=False),
        sa.Column("last_number", sa.Integer(), nullable=False),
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
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "last_number >= 0", name=op.f("ck_reference_counters_last_number_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_reference_counters_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reference_counters")),
        sa.UniqueConstraint(
            "organization_id", "prefix", name=op.f("uq_reference_counters_organization_id_prefix")
        ),
    )
    op.create_table(
        "information_requests",
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("work_order_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            _text_enum(
                "kind",
                "complaint_clarification",
                "completion_details",
                "report_correction",
                "resolution_confirmation",
            ),
            nullable=False,
        ),
        sa.Column("addressee_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "addressee_role",
            _text_enum("addressee_role", "customer", "technician", "admin"),
            nullable=False,
        ),
        sa.Column(
            "requested_by_type",
            _text_enum("requested_by_type", "user", "system", "workflow"),
            nullable=False,
        ),
        sa.Column("requested_by_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "source",
            _text_enum(
                "source",
                "review_changes_requested",
                "completion_validation",
                "report_review_changes_requested",
                "report_accepted",
            ),
            nullable=False,
        ),
        sa.Column("approval_request_id", sa.Uuid(), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            _text_enum("status", "open", "answered", "closed", "cancelled", "expired"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reminder_count", sa.Integer(), nullable=False),
        sa.Column("last_reminder_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(requested_by_type = 'user') = (requested_by_user_id IS NOT NULL)",
            name=op.f("ck_information_requests_user_requester_has_id"),
        ),
        sa.CheckConstraint(
            "addressee_role IN ('customer', 'technician')",
            name=op.f("ck_information_requests_addressee_can_act"),
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_information_requests_version_positive")),
        sa.ForeignKeyConstraint(
            ["addressee_user_id"],
            ["users.id"],
            name=op.f("fk_information_requests_addressee_user_id"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "approval_request_id"],
            ["approval_requests.organization_id", "approval_requests.id"],
            name="fk_information_requests_approval_request_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_information_requests_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_information_requests_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_information_requests_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"],
            ["users.id"],
            name=op.f("fk_information_requests_requested_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_information_requests")),
        sa.UniqueConstraint(
            "approval_request_id",
            "version",
            name=op.f("uq_information_requests_approval_request_id_version"),
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_information_requests_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_information_requests_addressee_user_id_status"),
        "information_requests",
        ["addressee_user_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_information_requests_organization_id_status_created_at"),
        "information_requests",
        ["organization_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_information_requests_open",
        "information_requests",
        ["complaint_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_table(
        "information_responses",
        sa.Column("information_request_id", sa.Uuid(), nullable=False),
        sa.Column("request_version", sa.Integer(), nullable=False),
        sa.Column("submitted_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "submitted_via", _text_enum("submitted_via", "chat_tool", "form"), nullable=False
        ),
        sa.Column("answers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence_item_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "information_request_id"],
            ["information_requests.organization_id", "information_requests.id"],
            name="fk_information_responses_information_request_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_information_responses_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name=op.f("fk_information_responses_submitted_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_information_responses")),
    )
    op.create_index(
        op.f("ix_information_responses_information_request_id_created_at"),
        "information_responses",
        ["information_request_id", "created_at"],
        unique=False,
    )
    op.add_column("approval_requests", sa.Column("reason", sa.Text(), nullable=True))
    op.add_column("approval_requests", sa.Column("closed_reason", sa.Text(), nullable=True))
    op.add_column(
        "complaints",
        sa.Column(
            "severity",
            _text_enum("severity", "safety_risk", "not_working", "partly_working", "minor"),
            nullable=True,
        ),
    )
    op.add_column(
        "complaints",
        sa.Column(
            "priority",
            _text_enum("priority", "low", "normal", "high", "urgent"),
            server_default="normal",
            nullable=False,
        ),
    )
    op.add_column(
        "complaints", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "complaints",
        sa.Column(
            "closed_by",
            _text_enum("closed_by", "customer", "system_timeout", "admin"),
            nullable=True,
        ),
    )
    op.add_column(
        "complaints", sa.Column("reopen_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "complaints", sa.Column("last_reopened_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "complaints", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("complaints", sa.Column("cancelled_by_user_id", sa.Uuid(), nullable=True))
    op.add_column(
        "complaints",
        sa.Column(
            "cancel_reason_code",
            _text_enum("cancel_reason_code", "customer_request", "duplicate", "admin_decision"),
            nullable=True,
        ),
    )
    op.add_column("complaints", sa.Column("cancel_reason_text", sa.Text(), nullable=True))
    op.add_column("complaints", sa.Column("related_complaint_id", sa.Uuid(), nullable=True))
    op.add_column(
        "complaints",
        sa.Column(
            "relation_kind", _text_enum("relation_kind", "follow_up", "duplicate_of"), nullable=True
        ),
    )
    op.create_index(
        op.f("ix_complaints_related_complaint_id"),
        "complaints",
        ["related_complaint_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_complaints_related_complaint_id",
        "complaints",
        "complaints",
        ["organization_id", "related_complaint_id"],
        ["organization_id", "id"],
    )
    op.create_foreign_key(
        op.f("fk_complaints_cancelled_by_user_id"),
        "complaints",
        "users",
        ["cancelled_by_user_id"],
        ["id"],
    )
    # The defaults only fill existing rows; the application sets the value for new ones.
    op.alter_column("complaints", "priority", server_default=None)
    op.alter_column("complaints", "reopen_count", server_default=None)
    for name, condition in COMPLAINT_CHECKS.items():
        op.create_check_constraint(op.f(f"ck_complaints_{name}"), "complaints", condition)
    _start_counter("FO", "complaints")
    _start_counter("WO", "work_orders")


def downgrade() -> None:
    for name in COMPLAINT_CHECKS:
        op.drop_constraint(op.f(f"ck_complaints_{name}"), "complaints", type_="check")
    op.drop_constraint(op.f("fk_complaints_cancelled_by_user_id"), "complaints", type_="foreignkey")
    op.drop_constraint("fk_complaints_related_complaint_id", "complaints", type_="foreignkey")
    op.drop_index(op.f("ix_complaints_related_complaint_id"), table_name="complaints")
    op.drop_column("complaints", "relation_kind")
    op.drop_column("complaints", "related_complaint_id")
    op.drop_column("complaints", "cancel_reason_text")
    op.drop_column("complaints", "cancel_reason_code")
    op.drop_column("complaints", "cancelled_by_user_id")
    op.drop_column("complaints", "cancelled_at")
    op.drop_column("complaints", "last_reopened_at")
    op.drop_column("complaints", "reopen_count")
    op.drop_column("complaints", "closed_by")
    op.drop_column("complaints", "completed_at")
    op.drop_column("complaints", "priority")
    op.drop_column("complaints", "severity")
    op.drop_column("approval_requests", "closed_reason")
    op.drop_column("approval_requests", "reason")
    op.drop_index(
        op.f("ix_information_responses_information_request_id_created_at"),
        table_name="information_responses",
    )
    op.drop_table("information_responses")
    op.drop_index(
        "uq_information_requests_open",
        table_name="information_requests",
        postgresql_where=sa.text("status = 'open'"),
    )
    op.drop_index(
        op.f("ix_information_requests_organization_id_status_created_at"),
        table_name="information_requests",
    )
    op.drop_index(
        op.f("ix_information_requests_addressee_user_id_status"), table_name="information_requests"
    )
    op.drop_table("information_requests")
    op.drop_table("reference_counters")
