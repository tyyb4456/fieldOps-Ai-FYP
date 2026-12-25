"""knowledge

Revision ID: 0029
Revises: 0028
"""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_documents",
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "doc_type",
            sa.Enum(
                "manual",
                "parts",
                name="doc_type",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "audience",
            sa.Enum(
                "technical",
                "customer",
                name="audience",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("publisher", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=False),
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
            "language ~ '^[a-z]{2}$'", name=op.f("ck_knowledge_documents_language_format")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_knowledge_documents_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_documents")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_knowledge_documents_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_knowledge_documents_organization_id_created_at_id"),
        "knowledge_documents",
        ["organization_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "knowledge_doc_versions",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "quarantined",
                "checked",
                "rejected",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "refusal",
            sa.Enum(
                "virus",
                "file_missing",
                "unreadable",
                "password",
                "too_many_pages",
                "no_text",
                name="refusal",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("checksum_sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("uploaded_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("file_deleted_at", sa.DateTime(timezone=True), nullable=True),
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
            "(status = 'quarantined') = (checked_at IS NULL)",
            name=op.f("ck_knowledge_doc_versions_checked_has_time"),
        ),
        sa.CheckConstraint(
            "(status = 'rejected') = (refusal IS NOT NULL)",
            name=op.f("ck_knowledge_doc_versions_rejected_has_refusal"),
        ),
        sa.CheckConstraint(
            "status IN ('quarantined', 'rejected') OR page_count > 0",
            name=op.f("ck_knowledge_doc_versions_checked_has_pages"),
        ),
        sa.CheckConstraint("number > 0", name=op.f("ck_knowledge_doc_versions_number_positive")),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_knowledge_doc_versions_size_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["knowledge_documents.organization_id", "knowledge_documents.id"],
            name="fk_knowledge_doc_versions_document_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_knowledge_doc_versions_organization_id"),
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_user_id"],
            ["users.id"],
            name=op.f("fk_knowledge_doc_versions_uploaded_by_user_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_doc_versions")),
        sa.UniqueConstraint(
            "document_id", "number", name=op.f("uq_knowledge_doc_versions_document_id_number")
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_knowledge_doc_versions_organization_id_id")
        ),
    )
    op.create_index(
        "ix_knowledge_doc_versions_file_to_delete",
        "knowledge_doc_versions",
        ["status"],
        unique=False,
        postgresql_where=sa.text("status = 'rejected' AND file_deleted_at IS NULL"),
    )
    op.create_index(
        op.f("ix_knowledge_doc_versions_organization_id_created_at"),
        "knowledge_doc_versions",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_knowledge_doc_versions_file",
        "knowledge_doc_versions",
        ["organization_id", "checksum_sha256"],
        unique=True,
        postgresql_where=sa.text("status <> 'rejected'"),
    )
    op.create_table(
        "knowledge_document_models",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("manufacturer", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["knowledge_documents.organization_id", "knowledge_documents.id"],
            name="fk_knowledge_document_models_document_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_knowledge_document_models_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_document_models")),
        sa.UniqueConstraint(
            "document_id",
            "manufacturer",
            "model",
            name=op.f("uq_knowledge_document_models_document_id_manufacturer_model"),
        ),
    )
    op.create_table(
        "ingestion_jobs",
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "processing",
                "succeeded",
                "failed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "stage",
            sa.Enum(
                "virus_scan",
                "reading",
                name="stage",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column(
            "problem",
            sa.Enum(
                "scanner_unavailable",
                "scan_failed",
                "limit_reached",
                "reading_failed",
                "gave_up",
                "unexpected",
                name="problem",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("claimed_by", sa.Text(), nullable=True),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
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
            name=op.f("ck_ingestion_jobs_failed_has_problem"),
        ),
        sa.CheckConstraint(
            "(status = 'queued') = (stage IS NULL)",
            name=op.f("ck_ingestion_jobs_started_has_stage"),
        ),
        sa.CheckConstraint(
            "(status IN ('succeeded', 'failed')) = (ended_at IS NOT NULL)",
            name=op.f("ck_ingestion_jobs_ended_has_time"),
        ),
        sa.CheckConstraint(
            "(claimed_by IS NULL) = (claimed_until IS NULL)",
            name=op.f("ck_ingestion_jobs_claim_is_complete"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "document_version_id"],
            ["knowledge_doc_versions.organization_id", "knowledge_doc_versions.id"],
            name="fk_ingestion_jobs_document_version_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_ingestion_jobs_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_jobs")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_ingestion_jobs_organization_id_id")
        ),
    )
    op.create_index(
        op.f("ix_ingestion_jobs_document_version_id_created_at"),
        "ingestion_jobs",
        ["document_version_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_ingestion_jobs_open",
        "ingestion_jobs",
        ["document_version_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'processing')"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_ingestion_jobs_open",
        table_name="ingestion_jobs",
        postgresql_where=sa.text("status IN ('queued', 'processing')"),
    )
    op.drop_index(
        op.f("ix_ingestion_jobs_document_version_id_created_at"), table_name="ingestion_jobs"
    )
    op.drop_table("ingestion_jobs")
    op.drop_table("knowledge_document_models")
    op.drop_index(
        "uq_knowledge_doc_versions_file",
        table_name="knowledge_doc_versions",
        postgresql_where=sa.text("status <> 'rejected'"),
    )
    op.drop_index(
        op.f("ix_knowledge_doc_versions_organization_id_created_at"),
        table_name="knowledge_doc_versions",
    )
    op.drop_index(
        "ix_knowledge_doc_versions_file_to_delete",
        table_name="knowledge_doc_versions",
        postgresql_where=sa.text("status = 'rejected' AND file_deleted_at IS NULL"),
    )
    op.drop_table("knowledge_doc_versions")
    op.drop_index(
        op.f("ix_knowledge_documents_organization_id_created_at_id"),
        table_name="knowledge_documents",
    )
    op.drop_table("knowledge_documents")
