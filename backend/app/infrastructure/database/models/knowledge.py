"""Documents of the knowledge base, their files, and the checks of these files (Doc 03 §4.14)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.knowledge.documents import (
    Audience,
    DocType,
    JobProblem,
    JobStage,
    JobStatus,
    Refusal,
    VersionStatus,
)
from app.infrastructure.database.base import (
    CreatedAtMixin,
    TenantBase,
    TimestampMixin,
    enum_type,
    tenant_fk,
)


class KnowledgeDocument(TimestampMixin, TenantBase):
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
        # The same file is only once in an organization, unless it was rejected.
        Index(
            "uq_knowledge_doc_versions_file",
            "organization_id",
            "checksum_sha256",
            unique=True,
            postgresql_where=text("status <> 'rejected'"),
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


class IngestionJob(TimestampMixin, TenantBase):
    """One check of a version, from the upload or a click to its result."""

    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        tenant_fk("ingestion_jobs", "document_version_id", "knowledge_doc_versions"),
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
    status: Mapped[JobStatus] = mapped_column(
        enum_type(JobStatus, "status"), default=JobStatus.QUEUED
    )
    stage: Mapped[JobStage | None] = mapped_column(enum_type(JobStage, "stage"))
    problem: Mapped[JobProblem | None] = mapped_column(enum_type(JobProblem, "problem"))
    # How often a worker has started.
    attempts: Mapped[int] = mapped_column(default=0)
    claimed_by: Mapped[str | None]
    claimed_until: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
