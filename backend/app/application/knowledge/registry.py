"""Persistence of the documents, their versions and their checks (Doc 03 §4.14)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.paging import Page
from app.domain.knowledge.documents import (
    Audience,
    DocType,
    Equipment,
    JobProblem,
    JobStage,
    JobStatus,
    Refusal,
    VersionStatus,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class NewDocument:
    title: str
    doc_type: DocType
    audience: Audience
    publisher: str | None
    # Two letters, such as "en".
    language: str
    # Empty: it is not about certain models.
    equipment: tuple[Equipment, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class NewVersion:
    id: UUID
    # As the manufacturer calls it.
    revision: str | None
    # Only to show it. It is never a path.
    file_name: str
    storage_key: str
    checksum_sha256: str
    size_bytes: int
    uploaded_by_user_id: UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class JobRecord:
    """One check of one file. For a client it is an operation (Doc 09 §14.2)."""

    id: UUID
    document_id: UUID
    version_id: UUID
    version_status: VersionStatus
    refusal: Refusal | None
    storage_key: str
    status: JobStatus
    # Where it is, or where it ended. None: nobody has started yet.
    stage: JobStage | None
    problem: JobProblem | None
    attempts: int
    claimed_by: str | None
    claimed_until: datetime | None
    created_at: datetime
    ended_at: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class VersionRecord:
    id: UUID
    # 1 for the first one of the document.
    number: int
    revision: str | None
    status: VersionStatus
    refusal: Refusal | None
    file_name: str
    size_bytes: int
    page_count: int | None
    uploaded_by: str
    created_at: datetime
    # The latest one.
    job: JobRecord


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentRecord:
    id: UUID
    title: str
    doc_type: DocType
    audience: Audience
    publisher: str | None
    language: str
    equipment: tuple[Equipment, ...]
    created_at: datetime
    # The newest first, and never empty. A list has only the newest one.
    versions: tuple[VersionRecord, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentFilter:
    # Of the newest version.
    status: VersionStatus | None = None
    doc_type: DocType | None = None
    audience: Audience | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SameFile:
    document_id: UUID
    title: str


class KnowledgeRepository(Protocol):
    def uploaded_since(self, since: datetime) -> int:
        """Locks the organization, so nobody else counts or uploads at the same moment."""
        ...

    def same_file(self, checksum_sha256: str) -> SameFile | None:
        """A version with this file that was not rejected."""
        ...

    def add_document(self, new: NewDocument) -> UUID: ...

    def add_version(self, document_id: UUID, new: NewVersion) -> None:
        """Raises ``NotFoundError`` when there is no such document."""
        ...

    def add_job(self, version_id: UUID) -> UUID: ...

    def get(self, document_id: UUID) -> DocumentRecord: ...

    def list(self, page: Page, wanted: DocumentFilter) -> Sequence[DocumentRecord]:
        """The newest first."""
        ...

    def lock_version(self, document_id: UUID, version_id: UUID) -> VersionRecord: ...

    def change_version(self, version_id: UUID, **values: object) -> None: ...

    def job(self, job_id: UUID, *, lock: bool = False) -> JobRecord: ...

    def change_job(self, job_id: UUID, **values: object) -> None: ...

    def rejected_file(self, version_id: UUID) -> str | None:
        """Locks the version. Its storage key, if it was rejected and still has a file."""
        ...


@dataclass(frozen=True, slots=True)
class KnowledgeRef:
    """Only enough to open the right organization."""

    id: UUID
    organization_id: UUID


class KnowledgeDirectory(Protocol):
    """Across all organizations, for the regular jobs."""

    def forgotten_jobs(self, *, before: datetime, limit: int) -> Sequence[KnowledgeRef]:
        """Open checks that nobody has, and no event will start."""
        ...

    def rejected_files(self, *, limit: int) -> Sequence[KnowledgeRef]:
        """Rejected versions whose file is still there."""
        ...
