"""CSV imports of setup data (Doc 03 §4.17)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.setup.imports import ImportProblem, ImportStatus, ImportType, RowAction
from app.infrastructure.database.base import (
    CreatedAtMixin,
    JsonObject,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class ImportJob(VersionMixin, TimestampMixin, TenantBase):
    """One uploaded file, from the upload to the result."""

    __tablename__ = "import_jobs"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("(claimed_by IS NULL) = (claimed_until IS NULL)", name="claim_is_complete"),
        CheckConstraint(
            "(status IN ('completed', 'completed_with_errors', 'failed', 'cancelled', 'expired'))"
            " = (ended_at IS NOT NULL)",
            name="ended_has_time",
        ),
        CheckConstraint(
            "status <> 'validated' OR (validated_at IS NOT NULL AND expires_at IS NOT NULL)",
            name="validated_has_times",
        ),
        CheckConstraint(
            "status NOT IN ('committing', 'completed', 'completed_with_errors')"
            " OR (committed_by_user_id IS NOT NULL AND committed_at IS NOT NULL)",
            name="committed_has_person",
        ),
        CheckConstraint("(status = 'failed') = (problem IS NOT NULL)", name="failed_has_problem"),
        # Only one at a time changes the records of a type.
        Index(
            "uq_import_jobs_committing",
            "organization_id",
            "type",
            unique=True,
            postgresql_where=text("status = 'committing'"),
        ),
        Index(None, "organization_id", "created_at", "id"),
        # For the regular jobs, which look at all organizations.
        Index("ix_import_jobs_not_purged", "status", postgresql_where=text("purged_at IS NULL")),
    )

    type: Mapped[ImportType] = mapped_column(enum_type(ImportType, "type"))
    status: Mapped[ImportStatus] = mapped_column(
        enum_type(ImportStatus, "status"), default=ImportStatus.UPLOADED
    )
    file_name: Mapped[str]
    storage_key: Mapped[str]
    checksum_sha256: Mapped[str]
    size_bytes: Mapped[int]
    total_count: Mapped[int]
    create_count: Mapped[int] = mapped_column(default=0)
    update_count: Mapped[int] = mapped_column(default=0)
    unchanged_count: Mapped[int] = mapped_column(default=0)
    warning_count: Mapped[int] = mapped_column(default=0)
    error_count: Mapped[int] = mapped_column(default=0)
    applied_count: Mapped[int] = mapped_column(default=0)
    created_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    validated_at: Mapped[datetime | None]
    # Nobody can confirm it after this.
    expires_at: Mapped[datetime | None]
    committed_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    committed_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    # The file and the rows are gone since then.
    purged_at: Mapped[datetime | None]
    problem: Mapped[ImportProblem | None] = mapped_column(enum_type(ImportProblem, "problem"))
    # The worker that has it at this moment.
    claimed_by: Mapped[str | None]
    claimed_until: Mapped[datetime | None]
    # How often a worker has started since the last progress.
    attempts: Mapped[int] = mapped_column(default=0)


class ImportRowRecord(CreatedAtMixin, TenantBase):
    """One row of a file. They are deleted some time after the import has ended."""

    __tablename__ = "import_rows"
    __table_args__ = (
        UniqueConstraint("import_job_id", "row_number"),
        tenant_fk("import_rows", "import_job_id", "import_jobs"),
        CheckConstraint("row_number > 1", name="row_number_below_header"),
        CheckConstraint("applied_at IS NULL OR action <> 'error'", name="applied_has_no_error"),
    )

    import_job_id: Mapped[UUID]
    # As a spreadsheet shows it.
    row_number: Mapped[int]
    natural_key: Mapped[str]
    action: Mapped[RowAction] = mapped_column(enum_type(RowAction, "action"))
    # Lists of code, column, and message.
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB())
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB())
    # The cells that were not empty.
    raw_values: Mapped[JsonObject]
    # How the record was when the file was checked. NULL: it did not exist.
    target_state: Mapped[str | None]
    # Saved together with the change itself, so a row is never applied twice.
    applied_at: Mapped[datetime | None]
    record_id: Mapped[UUID | None]
