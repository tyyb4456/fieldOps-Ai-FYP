"""Persistence of the documents, their versions, their jobs and their text (Doc 03 §4.14)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.knowledge.documents import Page as TextPage
from app.application.knowledge.documents import Piece
from app.application.paging import Page
from app.domain.knowledge.documents import (
    Audience,
    DocType,
    Equipment,
    JobKind,
    JobProblem,
    JobStage,
    JobStatus,
    PageProblem,
    PieceKind,
    Refusal,
    TextQuality,
    VersionAction,
    VersionStatus,
    version_actions,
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
    """One check or one preparation of a version. For a client it is an operation
    (Doc 09 §14.2)."""

    id: UUID
    kind: JobKind
    document_id: UUID
    version_id: UUID
    version_status: VersionStatus
    refusal: Refusal | None
    storage_key: str
    status: JobStatus
    # Where it is, or where it ended. None: nobody has started yet.
    stage: JobStage | None
    problem: JobProblem | None
    # Pages or chunks of this stage.
    done: int | None
    total: int | None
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
    # Whose chunks count. None: its text is not cut and embedded.
    index_job_id: UUID | None
    chunk_count: int | None
    # None: the text was not read to its end yet.
    quality: TextQuality | None
    storage_key: str
    file_deleted_at: datetime | None
    published_at: datetime | None
    superseded_at: datetime | None
    revoked_at: datetime | None
    revoke_reason: str | None
    uploaded_by: str
    created_at: datetime
    # The latest one.
    job: JobRecord

    @property
    def actions(self) -> tuple[VersionAction, ...]:
        return version_actions(
            self.status,
            self.job.status,
            is_ready=self.index_job_id is not None,
            has_file=self.file_deleted_at is None,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentRecord:
    id: UUID
    # Of its details, so that two admins do not overwrite each other.
    version: int
    title: str
    doc_type: DocType
    audience: Audience
    publisher: str | None
    language: str
    equipment: tuple[Equipment, ...]
    created_at: datetime
    # The newest first, and never empty. A list has only the newest one and the published one.
    versions: tuple[VersionRecord, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentFilter:
    # Of the newest version or the published one.
    status: VersionStatus | None = None
    doc_type: DocType | None = None
    audience: Audience | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadPage:
    number: int
    # Empty when it was not read.
    text: str
    problem: PageProblem | None


@dataclass(frozen=True, slots=True, kw_only=True)
class NewChunk:
    piece: Piece
    # Embedded before the text of the piece.
    context: str
    content_hash: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ChunkText:
    id: UUID
    # What is embedded.
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ChunkCount:
    total: int
    embedded: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SameFile:
    document_id: UUID
    title: str


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundChunk:
    """What decides about its place in a result."""

    id: UUID
    document_version_id: UUID
    position: int
    section: str
    kind: PieceKind
    # Cosine similarity to the question. -1: it cannot be compared.
    similarity: float
    # The codes of the question that it contains.
    terms: tuple[str, ...]
    equipment: tuple[Equipment, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundChunks:
    chunks: Sequence[FoundChunk]
    # Codes that are in some visible document, also of another kind than asked for.
    known: tuple[str, ...]
    # Some visible chunks have vectors of another model, so nobody compared them.
    has_other_models: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundText:
    id: UUID
    document_id: UUID
    document_version_id: UUID
    title: str
    doc_type: DocType
    number: int
    revision: str | None
    section: str
    page_start: int
    page_end: int
    text: str
    equipment: tuple[Equipment, ...]
    low_quality: bool


class KnowledgeRepository(Protocol):
    def uploaded_since(self, since: datetime) -> Sequence[datetime]:
        """Locks the organization, so nobody else counts or uploads at the same moment."""
        ...

    def same_file(self, checksum_sha256: str) -> SameFile | None:
        """A version with this file, unless it was rejected, or revoked and its file deleted."""
        ...

    def add_document(self, new: NewDocument) -> UUID: ...

    def add_version(self, document_id: UUID, new: NewVersion) -> None:
        """Raises ``NotFoundError`` when there is no such document."""
        ...

    def add_job(self, version_id: UUID, kind: JobKind) -> UUID: ...

    def get(self, document_id: UUID) -> DocumentRecord: ...

    def list(self, page: Page, wanted: DocumentFilter) -> Sequence[DocumentRecord]:
        """The newest first."""
        ...

    def lock_document(self, document_id: UUID) -> DocumentRecord:
        """With all its versions, which are locked too. Whoever needs a document and its versions
        locks in this order."""
        ...

    def change_document(
        self, document_id: UUID, values: Mapping[str, object], equipment: tuple[Equipment, ...]
    ) -> None:
        """The equipment is the whole list."""
        ...

    def lock_version(self, document_id: UUID | None, version_id: UUID) -> VersionRecord:
        """``document_id``: it has to belong to it, if this is given."""
        ...

    def change_version(self, version_id: UUID, **values: object) -> None: ...

    def job(self, job_id: UUID, *, lock: bool = False) -> JobRecord:
        """A lock is on its version too."""
        ...

    def change_job(self, job_id: UUID, **values: object) -> None: ...

    def cancel_open_job(self, version_id: UUID) -> JobKind | None:
        """The worker that has it saves nothing any more. The kind of the job, if there was one."""
        ...

    # --- Text ---

    def page_numbers(self, version_id: UUID) -> frozenset[int]:
        """Those that somebody has read, or has tried to read."""
        ...

    def add_pages(self, version_id: UUID, pages: Sequence[ReadPage]) -> None: ...

    def page(self, version_id: UUID, number: int) -> ReadPage | None: ...

    def text(self, version_id: UUID) -> tuple[TextPage, ...]:
        """All pages that were read, in their order."""
        ...

    def problem_pages(self, version_id: UUID) -> Mapping[PageProblem, tuple[int, ...]]: ...

    def forget_unread_pages(self, version_id: UUID) -> None:
        """So that the next preparation tries them again."""
        ...

    def delete_pages(self, version_id: UUID) -> None: ...

    # --- Chunks ---

    def add_chunks(
        self, version_id: UUID, job_id: UUID, chunks: Sequence[NewChunk], *, model: str
    ) -> None:
        """A text that this version has embedded before, with the same model, keeps its vector."""
        ...

    def count_chunks(self, job_id: UUID) -> ChunkCount: ...

    def chunks_to_embed(self, job_id: UUID, *, limit: int) -> Sequence[ChunkText]: ...

    def embedding_model(self, job_id: UUID) -> str | None:
        """Of the chunks of this job, if there are any."""
        ...

    def save_vectors(self, vectors: Mapping[UUID, Sequence[float]]) -> None: ...

    def delete_chunks(self, version_id: UUID, *, except_of: Sequence[UUID] = ()) -> None:
        """``except_of``: jobs whose chunks stay."""
        ...

    # --- Search ---

    def find_chunks(
        self,
        audience: Audience,
        *,
        terms: Sequence[str],
        model: str | None,
        vector: Sequence[float] | None,
        doc_type: DocType | None,
        nearest: int,
    ) -> FoundChunks:
        """All with one of the ``terms``, and the ``nearest`` ones among those of the ``model``.
        Only of published versions, and for ``customer`` only what is marked for customers."""
        ...

    def chunk_texts(self, chunk_ids: Sequence[UUID]) -> Mapping[UUID, FoundText]:
        """Only those that can still be found."""
        ...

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
        """Open jobs that nobody has, and no event will start."""
        ...

    def of_other_models(self, model: str) -> Sequence[KnowledgeRef]:
        """Published versions whose chunks were embedded by another model."""
        ...

    def rejected_files(self, *, limit: int) -> Sequence[KnowledgeRef]:
        """Rejected versions whose file is still there."""
        ...
