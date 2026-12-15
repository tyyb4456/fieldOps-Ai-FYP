"""Deletes drafts that no form used, and uploads that never finished (ADR 0008).

Three steps, each safe to repeat: mark the row ``rejected`` so that nobody can use it any more,
delete the stored files, delete the row. If anything breaks off in between, the next run finds
the ``rejected`` row and continues.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.application.context import ActorContext
from app.application.evidence.ports import EvidenceDirectory, EvidenceRecord
from app.application.evidence.upload import EVIDENCE, preview_key
from app.application.files import FileStorage
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import NotFoundError
from app.common.types import ActionSource, ActorType
from app.domain.evidence.enums import EvidenceStatus
from app.domain.evidence.rules import UNFINISHED_UPLOAD_HOURS, UNUSED_FILE_HOURS

FOUND_AT_ONCE = 200


def _cleaner(organization_id: UUID) -> ActorContext:
    """Without any permission: it only removes files that nobody uses."""
    return ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.WORKER
    )


def _is_unused(
    record: EvidenceRecord, *, drafts_before: datetime, unfinished_before: datetime
) -> bool:
    """Checked again under the lock: a form may have used the draft since it was found."""
    if record.status is EvidenceStatus.REJECTED:
        return True
    if record.status is EvidenceStatus.PENDING:
        return record.created_at < unfinished_before
    return record.used_for is None and record.created_at < drafts_before


class DiscardUnusedFiles:
    """It needs no permission because only the scheduler calls it."""

    def __init__(
        self,
        directory: EvidenceDirectory,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        *,
        unused_hours: int = UNUSED_FILE_HOURS,
    ) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage
        self._unused = timedelta(hours=unused_hours)

    def execute(self, *, now: datetime | None = None) -> int:
        """How many were deleted."""
        now = now or datetime.now(UTC)
        limits = {
            "drafts_before": now - self._unused,
            "unfinished_before": now - timedelta(hours=UNFINISHED_UPLOAD_HOURS),
        }
        seen: set[UUID] = set()
        deleted = 0
        while found := [
            ref
            for ref in self._directory.unused(**limits, limit=FOUND_AT_ONCE)
            if ref.id not in seen
        ]:
            for ref in found:
                seen.add(ref.id)
                deleted += self._discard(ref.organization_id, ref.id, **limits)
        return deleted

    def _discard(
        self,
        organization_id: UUID,
        evidence_id: UUID,
        *,
        drafts_before: datetime,
        unfinished_before: datetime,
    ) -> int:
        actor = _cleaner(organization_id)
        with self._open_unit_of_work(actor) as uow:
            try:
                record = uow.evidence.get(evidence_id, lock=True)
            except NotFoundError:
                return 0
            if not _is_unused(
                record, drafts_before=drafts_before, unfinished_before=unfinished_before
            ):
                return 0
            if record.status is not EvidenceStatus.REJECTED:
                uow.evidence.discard(evidence_id)
                uow.audit.record(
                    action="evidence.discarded",
                    resource_type=EVIDENCE,
                    resource_id=evidence_id,
                    changes={
                        "was": "unfinished" if record.status is EvidenceStatus.PENDING else "draft"
                    },
                )
                uow.commit()
        # Not inside a transaction, because a storage can be slow. Missing files are fine.
        self._storage.delete(record.storage_key)
        self._storage.delete(preview_key(record.storage_key))
        with self._open_unit_of_work(actor) as uow:
            uow.evidence.delete(evidence_id)
            uow.commit()
        return 1
