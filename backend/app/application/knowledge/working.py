"""How a worker holds a job of the knowledge base (Doc 08 §13).

A task can be delivered twice, and a worker can die in the middle. So a worker claims its job for
a time, and saves nothing any more once another one has it.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from uuid import UUID, uuid4

from app.application.context import ActorContext
from app.application.files import FileMissingError, FileStorage
from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.events import VERSION, ask_for, knowledge_worker
from app.application.knowledge.registry import JobRecord
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import AppError, ServiceUnavailableError
from app.domain.knowledge.documents import OPEN_JOBS, JobProblem, JobStage, JobStatus

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5


class ClaimLostError(Exception):
    """Another worker has the job now, or it was finished or cancelled."""


@contextmanager
def local_copy(storage: FileStorage, storage_key: str, work_folder: Path) -> Iterator[Path | None]:
    """The file for programs of this computer, in a folder of its own. None: it is gone."""
    work_folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=work_folder, ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "document.pdf"
        try:
            storage.copy_to(storage_key, path)
        except FileMissingError:
            yield None
        else:
            yield path


class JobWorker:
    consumer: ClassVar[str]
    claim_time: ClassVar[timedelta]
    first_stage: ClassVar[JobStage]
    # In the audit log, when the job did not work.
    failed_action: ClassVar[str]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _run(self, event_id: UUID, organization_id: UUID, job_id: UUID) -> None:
        worker = knowledge_worker(organization_id)
        claim = uuid4().hex
        job = self._start(worker, event_id, job_id, claim)
        if job is None:
            return
        try:
            self._try(worker, event_id, job, claim)
        except ClaimLostError:
            logger.info("job was taken over", extra={"job_id": str(job_id)})
        except ServiceUnavailableError:
            # The queue tries again, and should not wait for this claim to end.
            with suppress(AppError, ClaimLostError):
                self._change(worker, job_id, claim, claimed_by=None, claimed_until=None)
            raise

    def _try(self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str) -> None:
        try:
            if job.attempts >= MAX_ATTEMPTS:
                raise CheckFailedError(JobProblem.GAVE_UP)
            self._work(worker, event_id, job, claim)
        except CheckFailedError as error:
            self._fail(worker, event_id, job, claim, error.problem)
        except (ServiceUnavailableError, ClaimLostError):
            raise
        except Exception:
            # A bug. Trying again would not help, and the admin should not wait for nothing.
            logger.exception("job failed", extra={"job_id": str(job.id)})
            self._fail(worker, event_id, job, claim, JobProblem.UNEXPECTED)

    def _work(self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str) -> None:
        """Raises ``CheckFailedError`` when it does not work."""
        raise NotImplementedError

    # --- Saving ---------------------------------------------------------------------------

    def _start(
        self, worker: ActorContext, event_id: UUID, job_id: UUID, claim: str
    ) -> JobRecord | None:
        """None: there is nothing to do for this event."""
        now = datetime.now(UTC)
        with self._open_unit_of_work(worker) as uow:
            if uow.receipts.has(event_id, self.consumer):
                return None
            job = uow.knowledge.job(job_id, lock=True)
            if job.status not in OPEN_JOBS:
                uow.receipts.add(event_id, self.consumer)
                uow.commit()
                return None
            if job.claimed_until is not None and job.claimed_until > now:
                # If the worker that has it dies, somebody must look again.
                if uow.receipts.add(event_id, self.consumer):
                    ask_for(uow, job_id, job.kind, delay=self.claim_time)
                    uow.commit()
                return None
            uow.knowledge.change_job(
                job_id,
                status=JobStatus.PROCESSING,
                stage=self._stage(job),
                claimed_by=claim,
                claimed_until=now + self.claim_time,
                attempts=job.attempts + 1,
            )
            uow.commit()
            return job

    def _stage(self, job: JobRecord) -> JobStage:
        return self.first_stage

    def _hold(self, uow: UnitOfWork, job_id: UUID, claim: str) -> None:
        job = uow.knowledge.job(job_id, lock=True)
        if job.claimed_by != claim or job.status is not JobStatus.PROCESSING:
            raise ClaimLostError

    def _save(
        self,
        worker: ActorContext,
        job_id: UUID,
        claim: str,
        write: Callable[[UnitOfWork], None],
        **job: object,
    ) -> None:
        """One step. Nothing is saved if another worker has the job."""
        with self._open_unit_of_work(worker) as uow:
            self._hold(uow, job_id, claim)
            write(uow)
            uow.knowledge.change_job(job_id, **job)
            uow.commit()

    def _change(self, worker: ActorContext, job_id: UUID, claim: str, **values: object) -> None:
        self._save(worker, job_id, claim, lambda uow: None, **values)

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
        write: Callable[[UnitOfWork], None] = lambda uow: None,
    ) -> None:
        """All in one transaction: the job, its result, and the receipt of the event."""

        def finish(uow: UnitOfWork) -> None:
            uow.receipts.add(event_id, self.consumer)
            uow.knowledge.change_job(
                job.id,
                status=JobStatus.SUCCEEDED if problem is None else JobStatus.FAILED,
                problem=problem,
                ended_at=datetime.now(UTC),
            )
            write(uow)
            uow.audit.record(
                action=action, resource_type=VERSION, resource_id=job.version_id, reason=reason
            )

        self._save(worker, job.id, claim, finish, claimed_by=None, claimed_until=None)

    def _fail(
        self, worker: ActorContext, event_id: UUID, job: JobRecord, claim: str, problem: JobProblem
    ) -> None:
        logger.warning(
            "a document was not processed",
            extra={"job_id": str(job.id), "kind": job.kind.value, "problem": problem.value},
        )
        self._end(
            worker,
            event_id,
            job,
            claim,
            action=self.failed_action,
            reason=problem.value,
            problem=problem,
        )
