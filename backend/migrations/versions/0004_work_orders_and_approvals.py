"""Work orders, assignments, approvals, and evidence.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_orders",
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "created",
                "assigned",
                "in_progress",
                "awaiting_completion_details",
                "pending_report_review",
                "completed",
                "cancelled",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "scheduled_end > scheduled_start", name=op.f("ck_work_orders_schedule_order")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_work_orders_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_work_orders_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_orders")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_work_orders_organization_id_id")
        ),
        sa.UniqueConstraint(
            "organization_id", "reference", name=op.f("uq_work_orders_organization_id_reference")
        ),
    )
    op.create_index(
        op.f("ix_work_orders_organization_id_complaint_id_status"),
        "work_orders",
        ["organization_id", "complaint_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_orders_organization_id_status_created_at"),
        "work_orders",
        ["organization_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_work_orders_open_per_complaint",
        "work_orders",
        ["complaint_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('completed', 'cancelled')"),
    )
    op.create_table(
        "technician_assignments",
        sa.Column("work_order_id", sa.Uuid(), nullable=False),
        sa.Column("technician_profile_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "proposed",
                "pending_approval",
                "approved",
                "rejected",
                "cancelled",
                "active",
                "completed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "proposed_by_type",
            sa.Enum(
                "user",
                "system",
                "workflow",
                name="proposed_by_type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("proposed_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("criteria_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "(proposed_by_type = 'user') = (proposed_by_user_id IS NOT NULL)",
            name=op.f("ck_technician_assignments_user_proposer_has_id"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "technician_profile_id"],
            ["technician_profiles.organization_id", "technician_profiles.id"],
            name="fk_technician_assignments_technician_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_technician_assignments_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_technician_assignments_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["proposed_by_user_id"],
            ["users.id"],
            name=op.f("fk_technician_assignments_proposed_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_technician_assignments")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_technician_assignments_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_technician_assignments_organization_id_work_order_id"),
        "technician_assignments",
        ["organization_id", "work_order_id"],
        unique=False,
    )
    op.create_index(
        "ix_technician_assignments_workload",
        "technician_assignments",
        ["organization_id", "technician_profile_id", "status"],
        unique=False,
    )
    op.create_table(
        "approval_requests",
        sa.Column(
            "approval_type",
            sa.Enum(
                "complaint_review",
                "assignment_review",
                "report_review",
                "cancellation_request",
                name="approval_type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "kind",
            sa.Enum(
                "initial",
                "reopen",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("work_order_id", sa.Uuid(), nullable=True),
        sa.Column("technician_assignment_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "approved",
                "rejected",
                "changes_requested",
                "cancelled",
                "expired",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "requested_by_type",
            sa.Enum(
                "user",
                "system",
                "workflow",
                name="requested_by_type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("requested_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("assigned_approver_user_id", sa.Uuid(), nullable=True),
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
            "(approval_type = 'complaint_review') = (kind IS NOT NULL)",
            name=op.f("ck_approval_requests_complaint_review_has_kind"),
        ),
        sa.CheckConstraint(
            "(requested_by_type = 'user') = (requested_by_user_id IS NOT NULL)",
            name=op.f("ck_approval_requests_user_requester_has_id"),
        ),
        sa.CheckConstraint(
            "approval_type <> 'assignment_review' OR technician_assignment_id IS NOT NULL",
            name=op.f("ck_approval_requests_assignment_review_has_assignment"),
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_approval_requests_version_positive")),
        sa.ForeignKeyConstraint(
            ["assigned_approver_user_id"],
            ["users.id"],
            name=op.f("fk_approval_requests_assigned_approver_user_id"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_approval_requests_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "technician_assignment_id"],
            ["technician_assignments.organization_id", "technician_assignments.id"],
            name="fk_approval_requests_technician_assignment_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_approval_requests_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_approval_requests_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"],
            ["users.id"],
            name=op.f("fk_approval_requests_requested_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_requests")),
        sa.UniqueConstraint(
            "complaint_id",
            "approval_type",
            "version",
            name=op.f("uq_approval_requests_complaint_id_approval_type_version"),
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_approval_requests_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_approval_requests_assigned_approver_user_id_status"),
        "approval_requests",
        ["assigned_approver_user_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_approval_requests_organization_id_status_created_at"),
        "approval_requests",
        ["organization_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_approval_requests_pending",
        "approval_requests",
        ["complaint_id", "approval_type"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "approval_decisions",
        sa.Column("approval_request_id", sa.Uuid(), nullable=False),
        sa.Column(
            "outcome",
            sa.Enum(
                "approved",
                "rejected",
                "changes_requested",
                name="outcome",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("decided_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_user_id"],
            ["users.id"],
            name=op.f("fk_approval_decisions_decided_by_user_id"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "approval_request_id"],
            ["approval_requests.organization_id", "approval_requests.id"],
            name="fk_approval_decisions_approval_request_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_approval_decisions_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_decisions")),
        sa.UniqueConstraint(
            "approval_request_id", name=op.f("uq_approval_decisions_approval_request_id")
        ),
    )
    op.create_table(
        "evidence_items",
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("work_order_id", sa.Uuid(), nullable=True),
        sa.Column("submitted_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "evidence_type",
            sa.Enum(
                "photo",
                "video",
                "document",
                name="evidence_type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "available",
                "rejected",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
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
            "checksum_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_evidence_items_checksum_format")
        ),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_evidence_items_size_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_evidence_items_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_evidence_items_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_evidence_items_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name=op.f("fk_evidence_items_submitted_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evidence_items")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_evidence_items_storage_key")),
    )
    op.create_index(
        op.f("ix_evidence_items_organization_id_complaint_id_created_at"),
        "evidence_items",
        ["organization_id", "complaint_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_evidence_items_organization_id_work_order_id_created_at"),
        "evidence_items",
        ["organization_id", "work_order_id", "created_at"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_conversations_linked_work_order_id"),
        "conversations",
        "work_orders",
        ["organization_id", "linked_work_order_id"],
        ["organization_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_conversations_linked_work_order_id"), "conversations", type_="foreignkey"
    )
    op.drop_table("evidence_items")
    op.drop_table("approval_decisions")
    op.drop_table("approval_requests")
    op.drop_table("technician_assignments")
    op.drop_table("work_orders")
