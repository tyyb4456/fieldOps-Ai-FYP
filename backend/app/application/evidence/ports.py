"""What the use cases for photos and files need from the database (Doc 03 §4.10)."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.evidence.enums import EvidenceStatus, EvidenceType, FileRefusal, FileUse
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceRecord:
    id: UUID
    complaint_id: UUID
    work_order_id: UUID | None
    submitted_by_user_id: UUID
    submitted_role: Role
    evidence_type: EvidenceType
    content_type: str
    size_bytes: int
    checksum_sha256: str
    original_file_name: str
    description: str | None
    storage_key: str
    status: EvidenceStatus
    # With ``refused``: why.
    refusal: FileRefusal | None
    used_for: FileUse | None
    used_by_id: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class NewEvidence:
    # Chosen before the row is saved, because the storage key contains it.
    id: UUID
    complaint_id: UUID
    work_order_id: UUID | None
    submitted_role: Role
    evidence_type: EvidenceType
    content_type: str
    size_bytes: int
    checksum_sha256: str
    original_file_name: str
    description: str | None
    storage_key: str
    used_for: FileUse | None
    used_by_id: UUID | None


class EvidenceRepository(Protocol):
    """Bound to one organization and one actor. ``visible`` and ``for_complaint`` return only
    what this actor may see (ADR 0008, decision 17)."""

    def add(self, new: NewEvidence) -> EvidenceRecord: ...

    def get(self, evidence_id: UUID, *, lock: bool = False) -> EvidenceRecord:
        """Any file of the organization, for the use cases that check it themselves.

        Raises ``NotFoundError``.
        """
        ...

    def lock_many(self, evidence_ids: Collection[UUID]) -> Sequence[EvidenceRecord]:
        """The ones that exist in this organization, locked, in a fixed order."""
        ...

    def visible(self, evidence_id: UUID) -> EvidenceRecord:
        """Raises ``NotFoundError`` also when the actor may not see it."""
        ...

    def for_complaint(self, complaint_id: UUID) -> Sequence[EvidenceRecord]:
        """Used and stored, the oldest first. Also what is being checked or was refused."""
        ...

    def count_for_complaint(self, complaint_id: UUID) -> int:
        """Every file that counts against the limit: also drafts and unfinished ones."""
        ...

    def times_since(self, user_id: UUID, since: datetime) -> Sequence[datetime]:
        """Uploads of this person in this organization. The cleanup deletes nothing that is
        younger than an hour, so none is missing. Until the transaction ends, this person cannot
        upload another one."""
        ...

    def finish(self, evidence_id: UUID, status: EvidenceStatus) -> EvidenceRecord:
        """The file is stored: it becomes available, or waits for its virus scan."""
        ...

    def count_check(self, evidence_id: UUID, *, at: datetime) -> None:
        """A virus scan starts."""
        ...

    def accept(self, evidence_id: UUID) -> None:
        """The scan found nothing."""
        ...

    def refuse(self, evidence_id: UUID, refusal: FileRefusal) -> None: ...

    def use(self, evidence_ids: Collection[UUID], used_for: FileUse, used_by_id: UUID) -> None: ...

    def discard(self, evidence_id: UUID) -> None:
        """Nobody can use it any more. The file is deleted next."""
        ...

    def delete(self, evidence_id: UUID) -> None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceRef:
    id: UUID
    organization_id: UUID


class EvidenceDirectory(Protocol):
    """Finds files of all organizations that the cleanup has to look at. Only their IDs."""

    def unused(
        self, *, drafts_before: datetime, unfinished_before: datetime, limit: int
    ) -> Sequence[EvidenceRef]:
        """Drafts older than the first time, uploads that did not finish before the second,
        and files whose deletion started."""
        ...

    def forgotten_checks(self, *, now: datetime, limit: int) -> Sequence[EvidenceRef]:
        """Files that wait for their virus scan without an event that will start one, and whose
        last scan is long enough ago."""
        ...
