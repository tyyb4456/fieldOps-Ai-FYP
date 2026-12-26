"""Documents of the knowledge base, their files, and the checks of these files (Doc 03 §4.14)."""

from datetime import datetime
from uuid import UUID

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.knowledge.documents import (
    EMBEDDING_DIMENSIONS,
    Audience,
    DocType,
    JobKind,
    JobProblem,
    JobStage,
    JobStatus,
    PageProblem,
    PieceKind,
    Refusal,
    VersionStatus,
)
from app.infrastructure.database.base import (
    CreatedAtMixin,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)

_KEEPS_ITS_FILE = (
    "status <> 'rejected' AND NOT (status = 'revoked' AND file_deleted_at IS NOT NULL)"
)


class KnowledgeDocument(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("language ~ '^[a-z]{2}$'", name="language_format"),
        Index(None, "organization_id", "created_at", "id"),
    )

    title: Mapped[str]
    doc_type: Mapped[DocType] = mapped_column(enum_type(DocType, "doc_type"))
    audience: Mapped[Audience] = mapped_column(
        enum_type(Audience, "audience"), default=Audience.TECHNICAL
    )
    publisher: Mapped[str | None]
    language: Mapped[str]


class KnowledgeDocumentModel(CreatedAtMixin, TenantBase):
    """What the document is about. Without a row it is not about certain models."""

    __tablename__ = "knowledge_document_models"
    __table_args__ = (
        UniqueConstraint("document_id", "manufacturer", "model"),
        tenant_fk("knowledge_document_models", "document_id", "knowledge_documents"),
    )

    document_id: Mapped[UUID]
    manufacturer: Mapped[str]
    model: Mapped[str]


class KnowledgeDocVersion(TimestampMixin, TenantBase):
    """One file of a document."""

    __tablename__ = "knowledge_doc_versions"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("document_id", "number"),
        tenant_fk("knowledge_doc_versions", "document_id", "knowledge_documents"),
        CheckConstraint("number > 0", name="number_positive"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint(
            "(status = 'rejected') = (refusal IS NOT NULL)", name="rejected_has_refusal"
        ),
        CheckConstraint("(status = 'quarantined') = (checked_at IS NULL)", name="checked_has_time"),
        CheckConstraint(
            "status IN ('quarantined', 'rejected') OR page_count > 0", name="checked_has_pages"
        ),
        # The same file is only once in an organization, unless it was rejected or deleted.
        Index(
            "uq_knowledge_doc_versions_file",
            "organization_id",
            "checksum_sha256",
            unique=True,
            postgresql_where=text(_KEEPS_ITS_FILE),
        ),
        # Nobody ever finds two versions of one document.
        Index(
            "uq_knowledge_doc_versions_published",
            "document_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
        # Of this very version, so nothing can point to the chunks of another one.
        ForeignKeyConstraint(
            ["organization_id", "id", "index_job_id"],
            [
                "ingestion_jobs.organization_id",
                "ingestion_jobs.document_version_id",
                "ingestion_jobs.id",
            ],
            name="fk_knowledge_doc_versions_index_job_id",
            use_alter=True,
        ),
        CheckConstraint(
            "status <> 'published' OR (index_job_id IS NOT NULL AND published_at IS NOT NULL)",
            name="published_is_ready",
        ),
        CheckConstraint(
            "index_job_id IS NULL OR status IN ('checked', 'published', 'superseded')",
            name="only_usable_is_ready",
        ),
        CheckConstraint("(status = 'revoked') = (revoked_at IS NOT NULL)", name="revoked_has_time"),
        CheckConstraint(
            "(status = 'superseded') = (superseded_at IS NOT NULL)", name="superseded_has_time"
        ),
        # For the limit of an hour.
        Index(None, "organization_id", "created_at"),
        Index(
            "ix_knowledge_doc_versions_file_to_delete",
            "status",
            postgresql_where=text("status = 'rejected' AND file_deleted_at IS NULL"),
        ),
    )

    document_id: Mapped[UUID]
    number: Mapped[int]
    revision: Mapped[str | None]
    status: Mapped[VersionStatus] = mapped_column(
        enum_type(VersionStatus, "status"), default=VersionStatus.QUARANTINED
    )
    refusal: Mapped[Refusal | None] = mapped_column(enum_type(Refusal, "refusal"))
    file_name: Mapped[str]
    storage_key: Mapped[str]
    checksum_sha256: Mapped[str]
    size_bytes: Mapped[int]
    page_count: Mapped[int | None]
    uploaded_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    checked_at: Mapped[datetime | None]
    file_deleted_at: Mapped[datetime | None]
    # Whose chunks count. None: there are none yet, or none any more.
    index_job_id: Mapped[UUID | None]
    chunk_count: Mapped[int | None]
    # Numbers of pages, after the text was read.
    pages_not_read: Mapped[int | None]
    pages_without_text: Mapped[int | None]
    pages_unreadable: Mapped[int | None]
    published_at: Mapped[datetime | None]
    published_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    superseded_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    revoked_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    revoke_reason: Mapped[str | None]


class IngestionJob(TimestampMixin, TenantBase):
    """One check or one preparation of a version, from the upload or a click to its result."""

    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        # For the keys of the versions and of the chunks.
        UniqueConstraint("organization_id", "document_version_id", "id"),
        tenant_fk("ingestion_jobs", "document_version_id", "knowledge_doc_versions"),
        CheckConstraint("done >= 0 AND done <= total", name="progress_fits"),
        CheckConstraint("(claimed_by IS NULL) = (claimed_until IS NULL)", name="claim_is_complete"),
        CheckConstraint("(status = 'failed') = (problem IS NOT NULL)", name="failed_has_problem"),
        CheckConstraint(
            "(status IN ('succeeded', 'failed')) = (ended_at IS NOT NULL)", name="ended_has_time"
        ),
        CheckConstraint("(status = 'queued') = (stage IS NULL)", name="started_has_stage"),
        # One at a time.
        Index(
            "uq_ingestion_jobs_open",
            "document_version_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
        Index(None, "document_version_id", "created_at"),
    )

    document_version_id: Mapped[UUID]
    kind: Mapped[JobKind] = mapped_column(enum_type(JobKind, "kind"), default=JobKind.CHECK)
    status: Mapped[JobStatus] = mapped_column(
        enum_type(JobStatus, "status"), default=JobStatus.QUEUED
    )
    stage: Mapped[JobStage | None] = mapped_column(enum_type(JobStage, "stage"))
    problem: Mapped[JobProblem | None] = mapped_column(enum_type(JobProblem, "problem"))
    # Pages or chunks of the stage where it is.
    done: Mapped[int | None]
    total: Mapped[int | None]
    # How often a worker has started without getting anywhere.
    attempts: Mapped[int] = mapped_column(default=0)
    claimed_by: Mapped[str | None]
    claimed_until: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]


class KnowledgePage(CreatedAtMixin, TenantBase):
    """The text of one page, as it was read. An admin looks at it before publishing, and a worker
    goes on from here after a crash."""

    __tablename__ = "knowledge_pages"
    __table_args__ = (
        UniqueConstraint("document_version_id", "number"),
        tenant_fk("knowledge_pages", "document_version_id", "knowledge_doc_versions"),
        CheckConstraint("number > 0", name="number_positive"),
    )

    document_version_id: Mapped[UUID]
    number: Mapped[int]
    # Markdown. Empty when the page was not read.
    text: Mapped[str]
    problem: Mapped[PageProblem | None] = mapped_column(enum_type(PageProblem, "problem"))


class KnowledgeChunk(CreatedAtMixin, TenantBase):
    """A piece of a version that is searched and cited.

    It counts only when the version is published and points to the job that made it
    (``index_job_id``). Status, audience and equipment are not copied here, so a change of them
    counts at once.
    """

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        # A job that starts again cannot make a piece twice.
        UniqueConstraint("ingestion_job_id", "position"),
        ForeignKeyConstraint(
            ["organization_id", "document_version_id", "ingestion_job_id"],
            [
                "ingestion_jobs.organization_id",
                "ingestion_jobs.document_version_id",
                "ingestion_jobs.id",
            ],
            name="fk_knowledge_chunks_ingestion_job_id",
        ),
        CheckConstraint("position >= 0", name="position_not_negative"),
        CheckConstraint("page_start > 0 AND page_end >= page_start", name="pages_in_order"),
        Index(None, "document_version_id"),
        Index("ix_knowledge_chunks_content_tsv", "content_tsv", postgresql_using="gin"),
    )

    document_version_id: Mapped[UUID]
    ingestion_job_id: Mapped[UUID]
    position: Mapped[int]
    text: Mapped[str]
    # The line with title, models and section. It is embedded before the text.
    context: Mapped[str]
    section: Mapped[str]
    page_start: Mapped[int]
    page_end: Mapped[int]
    kind: Mapped[PieceKind] = mapped_column(enum_type(PieceKind, "kind"))
    # Of what is embedded. The same text of the same model has the same vector.
    content_hash: Mapped[str]
    embedding_model: Mapped[str]
    # None: its job is not done yet.
    embedding: Mapped[list[float] | None] = mapped_column(VECTOR(EMBEDDING_DIMENSIONS))
    # For exact codes. PostgreSQL would read "F1/LED1" as the name of a file.
    content_tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple'::regconfig, translate(text, '/\\|', '   '))", persisted=True
        ),
    )
