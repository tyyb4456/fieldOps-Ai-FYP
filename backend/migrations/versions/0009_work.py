"""The work: required skills, updates, completion reports, and reviews without a technician.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def _text_enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=50)


def upgrade() -> None:
    op.create_table(
        "completion_submissions",
        sa.Column("work_order_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("submitted_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("work_performed", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("observations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("parts_used", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("outcome", _text_enum("outcome", "fixed", "not_fixed"), nullable=True),
        sa.Column("outcome_explanation", sa.Text(), nullable=True),
        sa.Column("technician_notes", sa.Text(), nullable=True),
        sa.Column("evidence_item_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "validation_result",
            _text_enum("validation_result", "incomplete", "complete"),
            nullable=False,
        ),
        sa.Column("missing_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "validation_result <> 'complete' OR outcome = 'fixed'"
            " OR (outcome = 'not_fixed' AND outcome_explanation IS NOT NULL)",
            name=op.f("ck_completion_submissions_complete_has_outcome"),
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_completion_submissions_version_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_completion_submissions_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_completion_submissions_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name=op.f("fk_completion_submissions_submitted_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_completion_submissions")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_completion_submissions_organization_id_id")
        ),
        sa.UniqueConstraint(
            "work_order_id", "version", name=op.f("uq_completion_submissions_work_order_id_version")
        ),
    )
    op.create_table(
        "work_order_required_skills",
        sa.Column("work_order_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column(
            "requirement", _text_enum("requirement", "required", "preferred"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "skill_id"],
            ["skill_catalog.organization_id", "skill_catalog.id"],
            name="fk_work_order_required_skills_skill_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_work_order_required_skills_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_work_order_required_skills_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_order_required_skills")),
        sa.UniqueConstraint(
            "work_order_id",
            "skill_id",
            name=op.f("uq_work_order_required_skills_work_order_id_skill_id"),
        ),
    )
    op.create_table(
        "work_order_updates",
        sa.Column("work_order_id", sa.Uuid(), nullable=False),
        sa.Column("author_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "update_type",
            _text_enum("update_type", "observation", "measurement", "work_performed", "note"),
            nullable=False,
        ),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("value", sa.Numeric(), nullable=True),
        sa.Column("unit", sa.Text(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(update_type = 'measurement') = (value IS NOT NULL)",
            name=op.f("ck_work_order_updates_measurement_has_value"),
        ),
        sa.CheckConstraint(
            "(value IS NULL) = (unit IS NULL)", name=op.f("ck_work_order_updates_value_has_unit")
        ),
        sa.ForeignKeyConstraint(
            ["author_user_id"], ["users.id"], name=op.f("fk_work_order_updates_author_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "work_order_id"],
            ["work_orders.organization_id", "work_orders.id"],
            name="fk_work_order_updates_work_order_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_work_order_updates_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_order_updates")),
    )
    op.create_index(
        op.f("ix_work_order_updates_work_order_id_created_at"),
        "work_order_updates",
        ["work_order_id", "created_at"],
        unique=False,
    )
    op.add_column(
        "approval_requests", sa.Column("completion_submission_id", sa.Uuid(), nullable=True)
    )
    op.create_foreign_key(
        "fk_approval_requests_completion_submission_id",
        "approval_requests",
        "completion_submissions",
        ["organization_id", "completion_submission_id"],
        ["organization_id", "id"],
    )
    op.add_column(
        "information_requests", sa.Column("completion_submission_id", sa.Uuid(), nullable=True)
    )
    op.create_unique_constraint(
        op.f("uq_information_requests_completion_submission_id_version"),
        "information_requests",
        ["completion_submission_id", "version"],
    )
    op.create_foreign_key(
        "fk_information_requests_completion_submission_id",
        "information_requests",
        "completion_submissions",
        ["organization_id", "completion_submission_id"],
        ["organization_id", "id"],
    )
    op.create_index(
        "uq_technician_assignments_open",
        "technician_assignments",
        ["work_order_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('approved', 'active')"),
    )
    op.create_check_constraint(
        op.f("ck_information_requests_one_cause"),
        "information_requests",
        "num_nonnulls(approval_request_id, completion_submission_id) = 1",
    )
    op.create_check_constraint(
        op.f("ck_approval_requests_report_review_has_submission"),
        "approval_requests",
        "approval_type <> 'report_review' OR completion_submission_id IS NOT NULL",
    )
    op.drop_constraint(
        op.f("ck_approval_requests_assignment_review_has_assignment"),
        "approval_requests",
        type_="check",
    )
    # Until now only the assignment was required. Its work order is the one to review.
    op.execute(
        """
        UPDATE approval_requests AS review
        SET work_order_id = assignment.work_order_id
        FROM technician_assignments AS assignment
        WHERE review.approval_type = 'assignment_review'
          AND review.work_order_id IS NULL
          AND assignment.id = review.technician_assignment_id
          AND assignment.organization_id = review.organization_id
        """
    )
    op.create_check_constraint(
        op.f("ck_approval_requests_assignment_review_has_work_order"),
        "approval_requests",
        "approval_type <> 'assignment_review' OR work_order_id IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_approval_requests_assignment_review_has_work_order"),
        "approval_requests",
        type_="check",
    )
    # Reviews without a technician exist by now. They are kept: the old rule is checked only
    # for new and changed rows.
    op.create_check_constraint(
        op.f("ck_approval_requests_assignment_review_has_assignment"),
        "approval_requests",
        "approval_type <> 'assignment_review' OR technician_assignment_id IS NOT NULL",
        postgresql_not_valid=True,
    )
    op.drop_constraint(
        op.f("ck_approval_requests_report_review_has_submission"),
        "approval_requests",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_information_requests_one_cause"), "information_requests", type_="check"
    )
    op.drop_index(
        "uq_technician_assignments_open",
        table_name="technician_assignments",
        postgresql_where=sa.text("status IN ('approved', 'active')"),
    )
    op.drop_constraint(
        "fk_information_requests_completion_submission_id",
        "information_requests",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("uq_information_requests_completion_submission_id_version"),
        "information_requests",
        type_="unique",
    )
    op.drop_column("information_requests", "completion_submission_id")
    op.drop_constraint(
        "fk_approval_requests_completion_submission_id", "approval_requests", type_="foreignkey"
    )
    op.drop_column("approval_requests", "completion_submission_id")
    op.drop_index(
        op.f("ix_work_order_updates_work_order_id_created_at"), table_name="work_order_updates"
    )
    op.drop_table("work_order_updates")
    op.drop_table("work_order_required_skills")
    op.drop_table("completion_submissions")
