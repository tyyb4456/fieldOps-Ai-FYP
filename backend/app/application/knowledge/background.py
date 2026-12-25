"""What workers do with a new document (Doc 08 §13).

First the virus scan, then the look into the PDF. The file stays in quarantine until both have
passed. A task can be delivered twice, and a worker can die in the middle: whoever comes next
starts the check again, because it changes nothing before its end.
"""

import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from app.application.context import ActorContext
from app.application.files import FileMissingError, FileStorage
from app.application.knowledge.checks import (
    CheckFailedError,
    FileRefusedError,
    PdfInspector,
    VirusScanner,
)
from app.application.knowledge.events import VERSION, ask_for_check, knowledge_worker
from app.application.knowledge.registry import JobRecord, KnowledgeDirectory, KnowledgeRef
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import AppError, ServiceUnavailableError
from app.domain.knowledge.documents import (
    OPEN_JOBS,
    JobProblem,
    JobStage,
    JobStatus,
    Refusal,
    VersionStatus,
)

logger = logging.getLogger(__name__)

CONSUMER = "check_document"
# Longer than the hard limit of a task, so nobody else starts while a worker still lives.
CLAIM_TIME = timedelta(minutes=11)
MAX_ATTEMPTS = 5
# Longer than any task should wait in the queue.
FORGOTTEN_AFTER = timedelta(minutes=15)
FOUND_AT_ONCE = 200


class _ClaimLostError(Exception):
    """Another worker has it now, or has finished it."""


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
        storage.delete(storage_key)
        uow.knowledge.change_version(version_id, file_deleted_at=datetime.now(UTC))
        uow.commit()
        return True


class CheckDocument:
    """It needs no permission because only a worker calls it, for an event that an upload has
    saved."""

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        scanner: VirusScanner,
        inspector: PdfInspector,
        *,
        work_folder: Path,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage
        self._scanner = scanner
        self._inspector = inspector
        self._work_folder = work_folder

    def execute(self, event_id: UUID, organization_id: UUID, job_id: UUID) -> None:
        worker = knowledge_worker(organization_id)
        claim = uuid4().hex
        job = self._start(worker, event_id, job_id, claim)
        if job is None:
            return
        try:
            self._check(worker, event_id, job, claim)
        except _ClaimLostError:
            logger.info("check was taken over", extra={"job_id": str(job_id)})
        except ServiceUnavailableError:
            # The queue tries again, and should not wait for this claim to end.
            with suppress(AppError, _ClaimLostError):
                self._change(worker, job_id, claim, claimed_by=None, claimed_until=None)
            raise

    def _check(self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str) -> None:
        try:
            if job.attempts >= MAX_ATTEMPTS:
                raise CheckFailedError(JobProblem.GAVE_UP)
            pages = self._look(worker, job, claim)
        except FileRefusedError as error:
            self._reject(worker, event_id, job, claim, error.refusal)
        except CheckFailedError as error:
            self._fail(worker, event_id, job, claim, error.problem)
        except (ServiceUnavailableError, _ClaimLostError):
            raise
        except Exception:
            # A bug. Trying again would not help, and the admin should not wait for nothing.
            logger.exception("check failed", extra={"job_id": str(job.id)})
            self._fail(worker, event_id, job, claim, JobProblem.UNEXPECTED)
        else:
            self._accept(worker, event_id, job, claim, pages)

    def _look(self, worker: ActorContext, job: JobRecord, claim: str) -> int:
        self._work_folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self._work_folder, ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "document.pdf"
            try:
                self._storage.copy_to(job.storage_key, path)
            except FileMissingError:
                raise FileRefusedError(Refusal.FILE_MISSING) from None
            # Before anything else opens it.
            self._scanner.scan(path)
            if not path.exists():
                # A virus protection that runs all the time was faster than the scan.
                raise FileRefusedError(Refusal.FILE_MISSING)
            self._change(worker, job.id, claim, stage=JobStage.READING)
            return self._inspector.inspect(path)

    # --- Saving ---------------------------------------------------------------------------

    def _start(
        self, worker: ActorContext, event_id: UUID, job_id: UUID, claim: str
    ) -> JobRecord | None:
        """None: there is nothing to do for this event."""
        now = datetime.now(UTC)
        with self._open_unit_of_work(worker) as uow:
            if uow.receipts.has(event_id, CONSUMER):
                return None
            job = uow.knowledge.job(job_id, lock=True)
            if job.status not in OPEN_JOBS:
                uow.receipts.add(event_id, CONSUMER)
                uow.commit()
                return None
            if job.claimed_until is not None and job.claimed_until > now:
                # If the worker that has it dies, somebody must look again.
                if uow.receipts.add(event_id, CONSUMER):
                    ask_for_check(uow, job_id, delay=CLAIM_TIME)
                    uow.commit()
                return None
            uow.knowledge.change_job(
                job_id,
                status=JobStatus.PROCESSING,
                stage=JobStage.VIRUS_SCAN,
                claimed_by=claim,
                claimed_until=now + CLAIM_TIME,
                attempts=job.attempts + 1,
            )
            uow.commit()
            return job

    def _hold(self, uow: UnitOfWork, job_id: UUID, claim: str) -> None:
        job = uow.knowledge.job(job_id, lock=True)
        if job.claimed_by != claim or job.status is not JobStatus.PROCESSING:
            raise _ClaimLostError

    def _change(self, worker: ActorContext, job_id: UUID, claim: str, **values: object) -> None:
        with self._open_unit_of_work(worker) as uow:
            self._hold(uow, job_id, claim)
            uow.knowledge.change_job(job_id, **values)
            uow.commit()

    def _end(
        self,
        worker: ActorContext,
        event_id: UUID,
        job: JobRecord,
        claim: str,
        *,
        action: str,
        reason: str | None = None,
        problem: JobProblem | None = None,
        **version: object,
    ) -> None:
        """All in one transaction: the check, its result, and the receipt of the event."""
        with self._open_unit_of_work(worker) as uow:
            self._hold(uow, job.id, claim)
            uow.receipts.add(event_id, CONSUMER)
            uow.knowledge.change_job(
                job.id,
                status=JobStatus.SUCCEEDED if problem is None else JobStatus.FAILED,
                problem=problem,
                ended_at=datetime.now(UTC),
                claimed_by=None,
                claimed_until=None,
            )
            if version:
                uow.knowledge.change_version(
                    job.version_id, checked_at=datetime.now(UTC), **version
                )
            uow.audit.record(
                action=action, resource_type=VERSION, resource_id=job.version_id, reason=reason
            )
            uow.commit()

    def _accept(
        self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str, pages: int
    ) -> None:
        self._end(
            worker,
            event_id,
            job,
            claim,
            action="knowledge.version_checked",
            status=VersionStatus.CHECKED,
            page_count=pages,
        )

    def _reject(
        self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str, refusal: Refusal
    ) -> None:
        self._end(
            worker,
            event_id,
            job,
            claim,
            action="knowledge.version_rejected",
            reason=refusal.value,
            status=VersionStatus.REJECTED,
            refusal=refusal,
        )
        try:
            delete_rejected_file(
                self._open_unit_of_work, self._storage, worker.organization_id, job.version_id
            )
        except AppError:
            # The regular job deletes it.
            logger.warning("a rejected file was not deleted yet")

    def _fail(
        self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str, problem: JobProblem
    ) -> None:
        logger.warning(
            "document was not checked", extra={"job_id": str(job.id), "problem": problem.value}
        )
        self._end(
            worker,
            event_id,
            job,
            claim,
            action="knowledge.check_failed",
            reason=problem.value,
            problem=problem,
        )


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
    """Asks again for checks that wait for a worker, but that no event will start.

    It needs no permission because only the scheduler calls it.
    """

    def __init__(self, directory: KnowledgeDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self, *, now: datetime | None = None) -> int:
        before = (now or datetime.now(UTC)) - FORGOTTEN_AFTER

        def resume(ref: KnowledgeRef) -> bool:
            with self._open_unit_of_work(knowledge_worker(ref.organization_id)) as uow:
                if uow.knowledge.job(ref.id, lock=True).status not in OPEN_JOBS:
                    return False
                ask_for_check(uow, ref.id)
                uow.commit()
                return True

        return _each(
            lambda: self._directory.forgotten_jobs(before=before, limit=FOUND_AT_ONCE), resume
        )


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
