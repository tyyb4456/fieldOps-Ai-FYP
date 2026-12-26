"""knowledge pages and chunks, publishing and revoking

Revision ID: 0030
Revises: 0029
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects import postgresql

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

_VERSIONS = "knowledge_doc_versions"
_JOBS = "ingestion_jobs"

# Column, values before, values that are new.
_VALUES = (
    (
        _VERSIONS,
        "status",
        ("quarantined", "checked", "rejected"),
        ("published", "superseded", "revoked"),
    ),
    (_JOBS, "stage", ("virus_scan", "reading"), ("extracting", "embedding")),
    (
        _JOBS,
        "problem",
        (
            "scanner_unavailable",
            "scan_failed",
            "limit_reached",
            "reading_failed",
            "gave_up",
            "unexpected",
        ),
        ("embedder_unavailable", "file_missing", "no_text", "too_much_text", "cancelled"),
    ),
)
_RULES = (
    (
        _VERSIONS,
        "published_is_ready",
        "status <> 'published' OR (index_job_id IS NOT NULL AND published_at IS NOT NULL)",
    ),
    (
        _VERSIONS,
        "only_usable_is_ready",
        "index_job_id IS NULL OR status IN ('checked', 'published', 'superseded')",
    ),
    (_VERSIONS, "revoked_has_time", "(status = 'revoked') = (revoked_at IS NOT NULL)"),
    (_VERSIONS, "superseded_has_time", "(status = 'superseded') = (superseded_at IS NOT NULL)"),
    (_JOBS, "progress_fits", "done >= 0 AND done <= total"),
)
_FILE_INDEX = "uq_knowledge_doc_versions_file"


def _allow(table: str, column: str, values: tuple[str, ...]) -> None:
    name = op.f(f"ck_{table}_{column}")
    op.drop_constraint(name, table, type_="check")
    listed = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(name, table, f"{column} IN ({listed})")


def _same_file_once(where: str) -> None:
    op.drop_index(_FILE_INDEX, table_name=_VERSIONS)
    op.create_index(
        _FILE_INDEX,
        _VERSIONS,
        ["organization_id", "checksum_sha256"],
        unique=True,
        postgresql_where=sa.text(where),
    )


def upgrade() -> None:
    # Does nothing where it is there already. The downgrade leaves it, because the database can have
    # had it before.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # First, because the chunks point to it.
    op.create_unique_constraint(
        op.f("uq_ingestion_jobs_organization_id_document_version_id_id"),
        "ingestion_jobs",
        ["organization_id", "document_version_id", "id"],
    )
    op.create_table(
        "knowledge_pages",
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "problem",
            sa.Enum(
                "not_read",
                "no_text",
                "unreadable_signs",
                name="problem",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("number > 0", name=op.f("ck_knowledge_pages_number_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "document_version_id"],
            ["knowledge_doc_versions.organization_id", "knowledge_doc_versions.id"],
            name="fk_knowledge_pages_document_version_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_knowledge_pages_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_pages")),
        sa.UniqueConstraint(
            "document_version_id",
            "number",
            name=op.f("uq_knowledge_pages_document_version_id_number"),
        ),
    )
    op.create_table(
        "knowledge_chunks",
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("ingestion_job_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=False),
        sa.Column("page_end", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "text",
                "table",
                "procedure",
                "warning",
                "diagram",
                "contents",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("embedding", VECTOR(384), nullable=True),
        sa.Column(
            "content_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('simple'::regconfig, translate(text, '/\\|', '   '))", persisted=True
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "page_start > 0 AND page_end >= page_start",
            name=op.f("ck_knowledge_chunks_pages_in_order"),
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_knowledge_chunks_position_not_negative")),
        sa.ForeignKeyConstraint(
            ["organization_id", "document_version_id", "ingestion_job_id"],
            [
                "ingestion_jobs.organization_id",
                "ingestion_jobs.document_version_id",
                "ingestion_jobs.id",
            ],
            name="fk_knowledge_chunks_ingestion_job_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_knowledge_chunks_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_chunks")),
        sa.UniqueConstraint(
            "ingestion_job_id",
            "position",
            name=op.f("uq_knowledge_chunks_ingestion_job_id_position"),
        ),
    )
    op.create_index(
        "ix_knowledge_chunks_content_tsv",
        "knowledge_chunks",
        ["content_tsv"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        op.f("ix_knowledge_chunks_document_version_id"),
        "knowledge_chunks",
        ["document_version_id"],
        unique=False,
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "kind",
            sa.Enum(
                "check",
                "prepare",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
            server_default="check",
        ),
    )
    op.alter_column("ingestion_jobs", "kind", server_default=None)
    op.add_column("ingestion_jobs", sa.Column("done", sa.Integer(), nullable=True))
    op.add_column("ingestion_jobs", sa.Column("total", sa.Integer(), nullable=True))
    op.add_column("knowledge_doc_versions", sa.Column("index_job_id", sa.Uuid(), nullable=True))
    op.add_column("knowledge_doc_versions", sa.Column("chunk_count", sa.Integer(), nullable=True))
    op.add_column(
        "knowledge_doc_versions", sa.Column("pages_not_read", sa.Integer(), nullable=True)
    )
    op.add_column(
        "knowledge_doc_versions", sa.Column("pages_without_text", sa.Integer(), nullable=True)
    )
    op.add_column(
        "knowledge_doc_versions", sa.Column("pages_unreadable", sa.Integer(), nullable=True)
    )
    op.add_column(
        "knowledge_doc_versions",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "knowledge_doc_versions", sa.Column("published_by_user_id", sa.Uuid(), nullable=True)
    )
    op.add_column(
        "knowledge_doc_versions",
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "knowledge_doc_versions", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "knowledge_doc_versions", sa.Column("revoked_by_user_id", sa.Uuid(), nullable=True)
    )
    op.add_column("knowledge_doc_versions", sa.Column("revoke_reason", sa.Text(), nullable=True))
    op.create_index(
        "uq_knowledge_doc_versions_published",
        "knowledge_doc_versions",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("status = 'published'"),
    )
    op.create_foreign_key(
        op.f("fk_knowledge_doc_versions_revoked_by_user_id"),
        "knowledge_doc_versions",
        "users",
        ["revoked_by_user_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_knowledge_doc_versions_published_by_user_id"),
        "knowledge_doc_versions",
        "users",
        ["published_by_user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_knowledge_doc_versions_index_job_id",
        "knowledge_doc_versions",
        "ingestion_jobs",
        ["organization_id", "id", "index_job_id"],
        ["organization_id", "document_version_id", "id"],
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.alter_column("knowledge_documents", "version", server_default=None)
    for table, column, before, new in _VALUES:
        _allow(table, column, before + new)
    for table, name, condition in _RULES:
        op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)
    # After its file was deleted, the same one may come again.
    _same_file_once(
        "status <> 'rejected' AND NOT (status = 'revoked' AND file_deleted_at IS NOT NULL)"
    )


def downgrade() -> None:
    # Before, nothing could be found, so a checked file is what is nearest.
    for table, name, _ in _RULES:
        op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.execute(
        "UPDATE knowledge_doc_versions SET status = 'rejected', refusal = 'file_missing'"
        " WHERE status = 'revoked' AND file_deleted_at IS NOT NULL"
    )
    op.execute(
        "UPDATE knowledge_doc_versions SET status = 'checked', index_job_id = NULL"
        " WHERE status IN ('published', 'superseded', 'revoked')"
    )
    op.execute("UPDATE knowledge_doc_versions SET index_job_id = NULL")
    op.execute("DELETE FROM knowledge_chunks")
    op.execute("DELETE FROM ingestion_jobs WHERE kind = 'prepare'")
    for table, column, before, _ in _VALUES:
        _allow(table, column, before)
    _same_file_once("status <> 'rejected'")
    op.drop_column("knowledge_documents", "version")
    op.drop_constraint(
        "fk_knowledge_doc_versions_index_job_id", "knowledge_doc_versions", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_knowledge_doc_versions_published_by_user_id"),
        "knowledge_doc_versions",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_knowledge_doc_versions_revoked_by_user_id"),
        "knowledge_doc_versions",
        type_="foreignkey",
    )
    op.drop_index(
        "uq_knowledge_doc_versions_published",
        table_name="knowledge_doc_versions",
        postgresql_where=sa.text("status = 'published'"),
    )
    op.drop_column("knowledge_doc_versions", "revoke_reason")
    op.drop_column("knowledge_doc_versions", "revoked_by_user_id")
    op.drop_column("knowledge_doc_versions", "revoked_at")
    op.drop_column("knowledge_doc_versions", "superseded_at")
    op.drop_column("knowledge_doc_versions", "published_by_user_id")
    op.drop_column("knowledge_doc_versions", "published_at")
    op.drop_column("knowledge_doc_versions", "pages_unreadable")
    op.drop_column("knowledge_doc_versions", "pages_without_text")
    op.drop_column("knowledge_doc_versions", "pages_not_read")
    op.drop_column("knowledge_doc_versions", "chunk_count")
    op.drop_column("knowledge_doc_versions", "index_job_id")
    op.drop_column("ingestion_jobs", "total")
    op.drop_column("ingestion_jobs", "done")
    op.drop_column("ingestion_jobs", "kind")
    op.drop_index(op.f("ix_knowledge_chunks_document_version_id"), table_name="knowledge_chunks")
    op.drop_index(
        "ix_knowledge_chunks_content_tsv", table_name="knowledge_chunks", postgresql_using="gin"
    )
    op.drop_table("knowledge_chunks")
    op.drop_table("knowledge_pages")
    op.drop_constraint(
        op.f("uq_ingestion_jobs_organization_id_document_version_id_id"),
        "ingestion_jobs",
        type_="unique",
    )
