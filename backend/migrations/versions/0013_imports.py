"""CSV imports: one row for each uploaded file, and one for each of its rows.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "import_jobs",
        sa.Column(
            "type",
            sa.Enum(
                "skills",
                "regions",
                "asset_types",
                "technicians",
                "customers",
                "contacts",
                "assets",
                name="type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "uploaded",
                "validating",
                "validated",
                "committing",
                "completed",
                "completed_with_errors",
                "failed",
                "cancelled",
                "expired",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("checksum_sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("create_count", sa.Integer(), nullable=False),
        sa.Column("update_count", sa.Integer(), nullable=False),
        sa.Column("unchanged_count", sa.Integer(), nullable=False),
        sa.Column("warning_count", sa.Integer(), nullable=False),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("applied_count", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("committed_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "problem",
            sa.Enum(
                "not_an_admin",
                "file_missing",
                "gave_up",
                "unexpected",
                name="problem",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column("claimed_by", sa.Text(), nullable=True),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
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
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(status = 'failed') = (problem IS NOT NULL)",
            name=op.f("ck_import_jobs_failed_has_problem"),
        ),
        sa.CheckConstraint(
            "(status IN ('completed', 'completed_with_errors', 'failed', 'cancelled', 'expired'))"
            " = (ended_at IS NOT NULL)",
            name=op.f("ck_import_jobs_ended_has_time"),
        ),
        sa.CheckConstraint(
            "status <> 'validated' OR (validated_at IS NOT NULL AND expires_at IS NOT NULL)",
            name=op.f("ck_import_jobs_validated_has_times"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('committing', 'completed', 'completed_with_errors')"
            " OR (committed_by_user_id IS NOT NULL AND committed_at IS NOT NULL)",
            name=op.f("ck_import_jobs_committed_has_person"),
        ),
        sa.CheckConstraint(
            "(claimed_by IS NULL) = (claimed_until IS NULL)",
            name=op.f("ck_import_jobs_claim_is_complete"),
        ),
        sa.ForeignKeyConstraint(
            ["committed_by_user_id"], ["users.id"], name=op.f("fk_import_jobs_committed_by_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f("fk_import_jobs_created_by_user_id")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_import_jobs_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_jobs")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_import_jobs_organization_id_id")
        ),
    )
    op.create_index(
        "ix_import_jobs_not_purged",
        "import_jobs",
        ["status"],
        unique=False,
        postgresql_where=sa.text("purged_at IS NULL"),
    )
    op.create_index(
        op.f("ix_import_jobs_organization_id_created_at_id"),
        "import_jobs",
        ["organization_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "uq_import_jobs_committing",
        "import_jobs",
        ["organization_id", "type"],
        unique=True,
        postgresql_where=sa.text("status = 'committing'"),
    )
    op.create_table(
        "import_rows",
        sa.Column("import_job_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("natural_key", sa.Text(), nullable=False),
        sa.Column(
            "action",
            sa.Enum(
                "create",
                "update",
                "unchanged",
                "error",
                name="action",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("errors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("raw_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("target_state", sa.Text(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("record_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "applied_at IS NULL OR action <> 'error'",
            name=op.f("ck_import_rows_applied_has_no_error"),
        ),
        sa.CheckConstraint("row_number > 1", name=op.f("ck_import_rows_row_number_below_header")),
        sa.ForeignKeyConstraint(
            ["organization_id", "import_job_id"],
            ["import_jobs.organization_id", "import_jobs.id"],
            name="fk_import_rows_import_job_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_import_rows_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_rows")),
        sa.UniqueConstraint(
            "import_job_id", "row_number", name=op.f("uq_import_rows_import_job_id_row_number")
        ),
    )


def downgrade() -> None:
    op.drop_table("import_rows")
    op.drop_index(
        "uq_import_jobs_committing",
        table_name="import_jobs",
        postgresql_where=sa.text("status = 'committing'"),
    )
    op.drop_index(op.f("ix_import_jobs_organization_id_created_at_id"), table_name="import_jobs")
    op.drop_index(
        "ix_import_jobs_not_purged",
        table_name="import_jobs",
        postgresql_where=sa.text("purged_at IS NULL"),
    )
    op.drop_table("import_jobs")
