"""The virus scan of an uploaded PDF by a worker (ADR 0015).

Photos are not scanned: the original is never stored, only a picture that the server has written
anew. A PDF is stored as it was sent, so nobody can open it before a scanner has said that it
found nothing. The form that uses it does not wait for that.

A scan changes nothing before its end, so it may run twice, and whoever comes after a crash
starts again. Only one of them saves its result, because it locks the file and looks once more.
"""

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from app.application.context import ActorContext
from app.application.evidence.ports import EvidenceDirectory, EvidenceRecord
from app.application.files import FileStorage, local_copy
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.scanning import (
    FileLockedError,
    ScanFailedError,
    VirusFoundError,
    VirusScanner,
)
from app.common.exceptions import NotFoundError
from app.common.types import ActionSource, ActorType
from app.domain.evidence.enums import EvidenceStatus, FileRefusal

logger = logging.getLogger(__name__)

EVIDENCE = "evidence"
CHECK_FILE_EVENT = "EvidenceCheckRequested"
FOUND_AT_ONCE = 200
# The first wait is longer than any task should stay in the queue. Each further one is twice as
# long, up to six hours.
FIRST_WAIT = timedelta(minutes=15)
LONGEST_WAIT = timedelta(hours=6)


def ask_for_check(uow: UnitOfWork, evidence_id: UUID) -> None:
    uow.outbox.add(
        event_type=CHECK_FILE_EVENT,
        aggregate_type=EVIDENCE,
        aggregate_id=evidence_id,
        payload={"evidence_id": str(evidence_id)},
    )


def file_worker(organization_id: UUID) -> ActorContext:
    """Without any permission: it only keeps the state of files."""
    return ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.WORKER
    )


class CheckFile:
    """It needs no permission because only a worker calls it, for an event that an upload has
    saved."""

    consumer = "check_file"

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        scanner: VirusScanner,
        *,
        work_folder: Path,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage
        self._scanner = scanner
        self._work_folder = work_folder

    def execute(self, event_id: UUID, organization_id: UUID, evidence_id: UUID) -> None:
        worker = file_worker(organization_id)
        record = self._start(worker, event_id, evidence_id)
        if record is None:
            return
        try:
            refusal = self._scan(record.storage_key)
        except ScanFailedError as error:
            # The file goes on waiting, and ``ResumeFileChecks`` asks for it again.
            logger.warning(
                "a file was not checked",
                extra={"evidence_id": str(evidence_id), "problem": error.problem.value},
            )
            with self._open_unit_of_work(worker) as uow:
                uow.receipts.add(event_id, self.consumer)
                uow.commit()
            return
        self._finish(worker, event_id, evidence_id, refusal)

    def _start(
        self, worker: ActorContext, event_id: UUID, evidence_id: UUID
    ) -> EvidenceRecord | None:
        """None: there is nothing to do for this event."""
        with self._open_unit_of_work(worker) as uow:
            if uow.receipts.has(event_id, self.consumer):
                return None
            record = self._waiting(uow, evidence_id)
            if record is None:
                uow.receipts.add(event_id, self.consumer)
            else:
                # Before the scan, so that a file which kills its worker waits longer each time.
                uow.evidence.count_check(evidence_id, at=datetime.now(UTC))
            uow.commit()
            return record

    @staticmethod
    def _waiting(uow: UnitOfWork, evidence_id: UUID) -> EvidenceRecord | None:
        """None: another worker was faster, or the cleanup has deleted the draft."""
        try:
            record = uow.evidence.get(evidence_id, lock=True)
        except NotFoundError:
            return None
        return record if record.status is EvidenceStatus.CHECKING else None

    def _scan(self, storage_key: str) -> FileRefusal | None:
        with local_copy(self._storage, storage_key, self._work_folder) as path:
            if path is None:
                return FileRefusal.FILE_MISSING
            try:
                self._scanner.scan(path)
            except VirusFoundError:
                return FileRefusal.VIRUS
            except FileLockedError:
                return FileRefusal.ENCRYPTED
            # A virus protection that runs all the time can be faster than the scan.
            return None if path.exists() else FileRefusal.FILE_MISSING

    def _finish(
        self,
        worker: ActorContext,
        event_id: UUID,
        evidence_id: UUID,
        refusal: FileRefusal | None,
    ) -> None:
        with self._open_unit_of_work(worker) as uow:
            uow.receipts.add(event_id, self.consumer)
            record = self._waiting(uow, evidence_id)
            if record is not None:
                if refusal is None:
                    uow.evidence.accept(evidence_id)
                else:
                    uow.evidence.refuse(evidence_id, refusal)
                    # Before the commit: if this fails, the file is checked again.
                    self._storage.delete(record.storage_key)
                uow.audit.record(
                    action="evidence.checked" if refusal is None else "evidence.refused",
                    resource_type=EVIDENCE,
                    resource_id=evidence_id,
                    reason=None if refusal is None else refusal.value,
                )
            uow.commit()


class ResumeFileChecks:
    """Asks again for files that wait for a check, but that no event will start: the scanner did
    not work, or a worker died.

    It needs no permission because only the scheduler calls it.
    """

    def __init__(self, directory: EvidenceDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self, *, now: datetime | None = None) -> int:
        """How many were asked for."""
        now = now or datetime.now(UTC)
        asked = 0
        seen: set[UUID] = set()
        while found := [
            ref
            for ref in self._directory.forgotten_checks(now=now, limit=FOUND_AT_ONCE)
            if ref.id not in seen
        ]:
            for ref in found:
                seen.add(ref.id)
                with self._open_unit_of_work(file_worker(ref.organization_id)) as uow:
                    try:
                        record = uow.evidence.get(ref.id, lock=True)
                    except NotFoundError:
                        continue
                    if record.status is not EvidenceStatus.CHECKING:
                        continue
                    ask_for_check(uow, ref.id)
                    uow.commit()
                    asked += 1
        return asked
