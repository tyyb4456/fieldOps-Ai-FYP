"""The check of a new document by a worker, and the regular jobs (Doc 08 §13).

First the virus scan, then the look into the PDF. The file stays in quarantine until both have
passed. Then ``prepare.py`` reads its text.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from app.application.context import ActorContext
from app.application.files import FileStorage, local_copy
from app.application.knowledge.checks import (
    CLEANED_NAME,
    CheckFailedError,
    FileRefusedError,
    PdfInspector,
)
from app.application.knowledge.events import VERSION, add_job, ask_for, knowledge_worker
from app.application.knowledge.originals import delete_files, save_original
from app.application.knowledge.registry import JobRecord, KnowledgeDirectory, KnowledgeRef
from app.application.knowledge.working import JobWorker
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.scanning import (
    FileLockedError,
    ScanFailedError,
    VirusFoundError,
    VirusScanner,
)
from app.common.exceptions import AppError
from app.domain.knowledge.documents import (
    OPEN_JOBS,
    JobKind,
    JobProblem,
    JobStage,
    Refusal,
    VersionAction,
    VersionStatus,
)

logger = logging.getLogger(__name__)

CLAIM_TIME = timedelta(minutes=11)
# Longer than any task should wait in the queue.
FORGOTTEN_AFTER = timedelta(minutes=15)
FOUND_AT_ONCE = 200


def delete_rejected_file(
    open_unit_of_work: UnitOfWorkFactory,
    storage: FileStorage,
    organization_id: UUID,
    version_id: UUID,
) -> bool:
    with open_unit_of_work(knowledge_worker(organization_id)) as uow:
        storage_key = uow.knowledge.rejected_file(version_id)
        if storage_key is None:
            return False
        # Before the commit: if this fails, the regular job finds the version again.
        delete_files(storage, storage_key)
        uow.knowledge.change_version(version_id, file_deleted_at=datetime.now(UTC))
        uow.commit()
        return True


class CheckDocument(JobWorker):
    """It needs no permission because only a worker calls it, for an event that an upload has
    saved. It changes nothing about the version before its end, so whoever comes after a crash
    starts again."""

    consumer = "check_document"
    # Longer than the hard limit of a task, so nobody else starts while a worker still lives.
    claim_time = CLAIM_TIME
    first_stage = JobStage.VIRUS_SCAN
    failed_action = "knowledge.check_failed"

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        scanner: VirusScanner,
        inspector: PdfInspector,
        *,
        work_folder: Path,
    ) -> None:
        super().__init__(open_unit_of_work)
        self._storage = storage
        self._scanner = scanner
        self._inspector = inspector
        self._work_folder = work_folder

    def execute(self, event_id: UUID, organization_id: UUID, job_id: UUID) -> None:
        self._run(event_id, organization_id, job_id)

    def _work(self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str) -> None:
        try:
            pages = self._look(worker, job, claim)
        except FileRefusedError as error:
            self._reject(worker, event_id, job, claim, error.refusal)
        else:
            self._accept(worker, event_id, job, claim, pages)

    def _look(self, worker: ActorContext, job: JobRecord, claim: str) -> int:
        with local_copy(self._storage, job.storage_key, self._work_folder) as path:
            if path is None:
                raise FileRefusedError(Refusal.FILE_MISSING)
            # Before anything else opens it.
            try:
                self._scanner.scan(path)
            except VirusFoundError:
                raise FileRefusedError(Refusal.VIRUS) from None
            except FileLockedError:
                raise FileRefusedError(Refusal.PASSWORD) from None
            except ScanFailedError as error:
                raise CheckFailedError(JobProblem(error.problem.value)) from None
            if not path.exists():
                # A virus protection that runs all the time was faster than the scan.
                raise FileRefusedError(Refusal.FILE_MISSING)
            self._change(worker, job.id, claim, stage=JobStage.READING)
            pages = self._inspector.inspect(path)
            if not save_original(self._storage, job.storage_key, path.with_name(CLEANED_NAME)):
                logger.warning("a document cannot be opened", extra={"job_id": str(job.id)})
            return pages

    def _accept(
        self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str, pages: int
    ) -> None:
        def accept(uow: UnitOfWork) -> None:
            uow.knowledge.change_version(
                job.version_id,
                checked_at=datetime.now(UTC),
                status=VersionStatus.CHECKED,
                page_count=pages,
            )
            # An admin looks at the text before publishing, so it is read at once.
            add_job(uow, job.version_id, JobKind.PREPARE)

        self._end(worker, event_id, job, claim, action="knowledge.version_checked", write=accept)

    def _reject(
        self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str, refusal: Refusal
    ) -> None:
        def reject(uow: UnitOfWork) -> None:
            uow.knowledge.change_version(
                job.version_id,
                checked_at=datetime.now(UTC),
                status=VersionStatus.REJECTED,
                refusal=refusal,
            )

        self._end(
            worker,
            event_id,
            job,
            claim,
            action="knowledge.version_rejected",
            reason=refusal.value,
            write=reject,
        )
        try:
            delete_rejected_file(
                self._open_unit_of_work, self._storage, worker.organization_id, job.version_id
            )
        except AppError:
            # The regular job deletes it.
            logger.warning("a rejected file was not deleted yet")


def _each(
    find: Callable[[], Sequence[KnowledgeRef]], change: Callable[[KnowledgeRef], bool]
) -> int:
    """Ends when nothing new is found."""
    seen: set[UUID] = set()
    changed = 0
    while found := [ref for ref in find() if ref.id not in seen]:
        for ref in found:
            seen.add(ref.id)
            changed += change(ref)
    return changed


class ResumeDocumentChecks:
    """Asks again for checks and preparations that wait for a worker, but that no event will start.

    It needs no permission because only the scheduler calls it.
    """

    def __init__(self, directory: KnowledgeDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self, *, now: datetime | None = None) -> int:
        before = (now or datetime.now(UTC)) - FORGOTTEN_AFTER

        def resume(ref: KnowledgeRef) -> bool:
            with self._open_unit_of_work(knowledge_worker(ref.organization_id)) as uow:
                job = uow.knowledge.job(ref.id, lock=True)
                if job.status not in OPEN_JOBS:
                    return False
                ask_for(uow, ref.id, job.kind)
                uow.commit()
                return True

        return _each(
            lambda: self._directory.forgotten_jobs(before=before, limit=FOUND_AT_ONCE), resume
        )


class PrepareForNewModel:
    """Prepares every published version again whose chunks come from another embedding model. Its
    vectors cannot be compared with those of the new one.

    It needs no permission because only the operator command calls it.
    """

    def __init__(self, directory: KnowledgeDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self, model: str) -> int:
        asked = 0
        for ref in self._directory.of_other_models(model):
            with self._open_unit_of_work(knowledge_worker(ref.organization_id)) as uow:
                version = uow.knowledge.lock_version(None, ref.id)
                # Somebody may have been faster.
                if VersionAction.PREPARE not in version.actions:
                    continue
                add_job(uow, ref.id, JobKind.PREPARE)
                uow.audit.record(
                    action="knowledge.preparation_requested",
                    resource_type=VERSION,
                    resource_id=ref.id,
                )
                uow.commit()
                asked += 1
        return asked


class DeleteRejectedDocuments:
    """Deletes the files of rejected versions that are still there, because a worker died.

    It needs no permission because only the scheduler calls it.
    """

    def __init__(
        self,
        directory: KnowledgeDirectory,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
    ) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage

    def execute(self) -> int:
        return _each(
            lambda: self._directory.rejected_files(limit=FOUND_AT_ONCE),
            lambda ref: delete_rejected_file(
                self._open_unit_of_work, self._storage, ref.organization_id, ref.id
            ),
        )
