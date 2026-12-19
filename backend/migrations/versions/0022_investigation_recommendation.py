"""Investigation reports, technician recommendations, and the round of an assignment review
(Phase 7, Part C).

Existing assignment reviews get their attempt from the rejections before them, counted since
the work order's last approved review. None of them becomes a manual selection: the cap starts
with this version.

Revision ID: 0022
Revises: 0021
"""

from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def _created_at() -> sa.Column[datetime]:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def _status_enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=50)


def upgrade() -> None:
    op.create_table(
        "investigation_reports",
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("work_order_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_run_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "status", _status_enum("status", "plain", "completed", "unavailable"), nullable=False
        ),
        sa.Column(
            "reason",
            _status_enum(
                "reason", "model_error", "budget", "time_limit", "call_limit", "invalid_output"
            ),
            nullable=True,
        ),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("findings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("searches", sa.Integer(), nullable=False),
        sa.Column("model_calls", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.CheckConstraint("version > 0", name=op.f("ck_investigation_reports_version_positive")),
        sa.CheckConstraint(
            "(status = 'unavailable') = (reason IS NOT NULL)",
            name=op.f("ck_investigation_reports_unavailable_has_reason"),
        ),
        sa.CheckConstraint(
            "searches >= 0 AND model_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0",
            name=op.f("ck_investigation_reports_counts_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_investigation_reports_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_investigation_reports_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "workflow_run_id"],
            ["workflow_runs.organization_id", "workflow_runs.id"],
            name="fk_investigation_reports_workflow_run_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_investigation_reports_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigation_reports")),
        sa.UniqueConstraint(
            "complaint_id", "version", name=op.f("uq_investigation_reports_complaint_id_version")
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_investigation_reports_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_investigation_reports_organization_id_work_order_id"),
        "investigation_reports",
        ["organization_id", "work_order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_investigation_reports_created_at"),
        "investigation_reports",
        ["created_at"],
        unique=False,
    )

    op.create_table(
        "technician_recommendations",
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("work_order_id", sa.Uuid(), nullable=False),
        sa.Column("investigation_report_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("ranking_version", sa.Text(), nullable=False),
        sa.Column("candidates", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ineligible_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("feedback", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.CheckConstraint(
            "version > 0", name=op.f("ck_technician_recommendations_version_positive")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "complaint_id"],
            ["complaints.organization_id", "complaints.id"],
            name="fk_technician_recommendations_complaint_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_technician_recommendations_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "investigation_report_id"],
            ["investigation_reports.organization_id", "investigation_reports.id"],
            name="fk_technician_recommendations_investigation_report_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_technician_recommendations_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_technician_recommendations")),
        sa.UniqueConstraint(
            "complaint_id",
            "version",
            name=op.f("uq_technician_recommendations_complaint_id_version"),
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_technician_recommendations_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_technician_recommendations_organization_id_work_order_id"),
        "technician_recommendations",
        ["organization_id", "work_order_id"],
        unique=False,
    )

    op.add_column("approval_requests", sa.Column("recommendation_id", sa.Uuid(), nullable=True))
    op.add_column("approval_requests", sa.Column("attempt", sa.Integer(), nullable=True))
    op.add_column(
        "approval_requests",
        sa.Column(
            "manual_selection", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.execute(
        """
        UPDATE approval_requests AS r
        SET attempt = 1 + (
            SELECT count(*)
            FROM approval_requests AS p
            WHERE p.work_order_id = r.work_order_id
              AND p.approval_type = 'assignment_review'
              AND p.status = 'rejected'
              AND p.created_at < r.created_at
              AND p.created_at > COALESCE(
                  (
                      SELECT max(a.created_at)
                      FROM approval_requests AS a
                      WHERE a.work_order_id = r.work_order_id
                        AND a.approval_type = 'assignment_review'
                        AND a.status = 'approved'
                        AND a.created_at < r.created_at
                  ),
                  '-infinity'
              )
        )
        WHERE r.approval_type = 'assignment_review'
        """
    )
    op.create_foreign_key(
        "fk_approval_requests_recommendation_id",
        "approval_requests",
        "technician_recommendations",
        ["organization_id", "recommendation_id"],
        ["organization_id", "id"],
    )
    op.create_check_constraint(
        op.f("ck_approval_requests_assignment_review_has_attempt"),
        "approval_requests",
        "(approval_type = 'assignment_review') = (attempt IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_approval_requests_attempt_positive"),
        "approval_requests",
        "attempt IS NULL OR attempt > 0",
    )
    op.create_check_constraint(
        op.f("ck_approval_requests_only_assignment_review_has_round"),
        "approval_requests",
        "approval_type = 'assignment_review'"
        " OR (NOT manual_selection AND recommendation_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_approval_requests_only_assignment_review_has_round"),
        "approval_requests",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_approval_requests_attempt_positive"), "approval_requests", type_="check"
    )
    op.drop_constraint(
        op.f("ck_approval_requests_assignment_review_has_attempt"),
        "approval_requests",
        type_="check",
    )
    op.drop_constraint(
        "fk_approval_requests_recommendation_id", "approval_requests", type_="foreignkey"
    )
    op.drop_column("approval_requests", "manual_selection")
    op.drop_column("approval_requests", "attempt")
    op.drop_column("approval_requests", "recommendation_id")
    op.drop_index(
        op.f("ix_technician_recommendations_organization_id_work_order_id"),
        table_name="technician_recommendations",
    )
    op.drop_table("technician_recommendations")
    op.drop_index(op.f("ix_investigation_reports_created_at"), table_name="investigation_reports")
    op.drop_index(
        op.f("ix_investigation_reports_organization_id_work_order_id"),
        table_name="investigation_reports",
    )
    op.drop_table("investigation_reports")
