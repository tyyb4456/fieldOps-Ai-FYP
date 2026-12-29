"""What workers do with CSV imports (Doc 08 §13.1).

A task can be delivered twice, and a worker can die in the middle. Everything that is done is
saved with the rows themselves, so whoever comes next continues after the last saved row.

The check runs each row in a transaction and does not commit it. So it finds exactly what the
apply will find, and changes nothing.
"""

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import batched
from time import monotonic
from uuid import UUID, uuid4

from app.application.context import ActorContext
from app.application.files import FileMissingError, FileStorage
from app.application.identity.ports import IdentityDirectory
from app.application.identity.sign_in import build_actor
from app.application.imports.events import (
    APPLY_EVENT,
    CHECK_EVENT,
    IMPORT,
    ask_worker,
    import_worker,
)
from app.application.imports.ports import (
    CheckedRow,
    ImportDirectory,
    ImportRecord,
    ImportRef,
    RowProblem,
)
from app.application.imports.rows import (
    ReadRow,
    column_names,
    read_row,
    read_rows,
    required_columns,
    row_problem,
    warning,
)
from app.application.imports.table import read_table
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.setup.common import Change
from app.common.exceptions import (
    AppError,
    ChangedSincePreviewError,
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from app.common.types import ActionSource
from app.domain.organizations.enums import UserStatus
from app.domain.setup.imports import (
    AT_WORK,
    BEING_CHECKED,
    FILE_NAME_GONE,
    ImportProblem,
    ImportStatus,
    ImportType,
    RowAction,
)

logger = logging.getLogger(__name__)

# How many rows are done before the progress is saved.
BATCH = 100
# Much longer than one batch takes. It starts again with each batch.
CLAIM_TIME = timedelta(minutes=2)
# After this, the rest is left to a new task, so no task gets near the time limit of Celery.
MAX_RUN = timedelta(minutes=4)
# Starts without any progress.
MAX_ATTEMPTS = 5
# Two people who save at the same moment. The database stops one of them.
ROW_ATTEMPTS = 3
# Longer than any task should wait in the queue.
FORGOTTEN_AFTER = timedelta(minutes=15)
FOUND_AT_ONCE = 200


class _ClaimLostError(Exception):
    """Somebody cancelled it, or another worker has it now."""


class _ImportFailedError(Exception):
    def __init__(self, problem: ImportProblem) -> None:
        super().__init__(problem)
        self.problem = problem


class _WorksOnImport:
    """Claims the import, does its rows in batches, and saves the result."""

    consumer: str
    event_type: str
    # The status in which this work can start or go on, and the one while it goes on.
    statuses: frozenset[ImportStatus]
    status: ImportStatus

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _run(self, event_id: UUID, organization_id: UUID, import_id: UUID) -> None:
        worker = import_worker(organization_id)
        claim = uuid4().hex
        job = self._start(worker, event_id, import_id, claim)
        if job is None:
            return
        try:
            if job.attempts >= MAX_ATTEMPTS:
                raise _ImportFailedError(ImportProblem.GAVE_UP)
            end = monotonic() + MAX_RUN.total_seconds()
            is_done = False
            for _ in self._batches(worker, job, claim):
                if monotonic() >= end:
                    break
            else:
                is_done = True
            self._finish(worker, event_id, import_id, claim, is_done=is_done)
        except _ClaimLostError:
            logger.info("import was taken over", extra={"import_id": str(import_id)})
        except ServiceUnavailableError:
            # The queue tries again. What was saved stays.
            raise
        except _ImportFailedError as error:
            self._fail(worker, event_id, import_id, claim, error.problem)
        except Exception:
            # A bug. Trying again would not help, and the admin should not wait for nothing.
            logger.exception("import failed", extra={"import_id": str(import_id)})
            self._fail(worker, event_id, import_id, claim, ImportProblem.UNEXPECTED)

    def _batches(self, worker: ActorContext, job: ImportRecord, claim: str) -> Iterator[None]:
        """Comes back after each batch that was saved."""
        raise NotImplementedError

    def _end(self, uow: UnitOfWork, job: ImportRecord) -> None:
        """All rows are done. The counts are right."""
        raise NotImplementedError

    def _one_row[T](
        self, actor: ActorContext, import_type: ImportType, work: Callable[[UnitOfWork], T]
    ) -> T | RowProblem:
        """In a transaction of its own, so one bad row never stops the others."""
        for attempt in range(1, ROW_ATTEMPTS + 1):
            try:
                with self._open_unit_of_work(actor) as uow:
                    return work(uow)
            except ServiceUnavailableError:
                raise
            except AppError as error:
                if error.code != ConflictError.default_code or attempt == ROW_ATTEMPTS:
                    return row_problem(import_type, error)
            except Exception:
                logger.exception("import row failed")
                break
        return RowProblem(
            code="UNEXPECTED", column=None, message="This row could not be saved. Try it again."
        )

    def _start(
        self, worker: ActorContext, event_id: UUID, import_id: UUID, claim: str
    ) -> ImportRecord | None:
        """None: there is nothing to do for this event."""
        now = datetime.now(UTC)
        with self._open_unit_of_work(worker) as uow:
            if uow.receipts.has(event_id, self.consumer):
                return None
            job = uow.imports.lock(import_id)
            if job.status not in self.statuses:
                # It was cancelled, or an earlier task has done it.
                uow.receipts.add(event_id, self.consumer)
                uow.commit()
                return None
            if job.claimed_until is not None and job.claimed_until > now:
                # If the worker that has it dies, somebody must look again.
                if uow.receipts.add(event_id, self.consumer):
                    ask_worker(uow, self.event_type, import_id, delay=CLAIM_TIME)
                    uow.commit()
                return None
            uow.imports.change(
                import_id,
                status=self.status,
                claimed_by=claim,
                claimed_until=now + CLAIM_TIME,
                attempts=job.attempts + 1,
            )
            uow.commit()
            return job

    def _held(self, uow: UnitOfWork, import_id: UUID, claim: str) -> ImportRecord:
        job = uow.imports.lock(import_id)
        if job.claimed_by != claim or job.status not in self.statuses:
            raise _ClaimLostError
        return job

    def _save_progress(
        self, worker: ActorContext, import_id: UUID, claim: str, *rows: CheckedRow
    ) -> None:
        with self._open_unit_of_work(worker) as uow:
            self._held(uow, import_id, claim)
            uow.imports.add_rows(import_id, rows)
            uow.imports.count_again(import_id)
            uow.imports.change(import_id, claimed_until=datetime.now(UTC) + CLAIM_TIME, attempts=0)
            uow.commit()

    def _finish(
        self, worker: ActorContext, event_id: UUID, import_id: UUID, claim: str, *, is_done: bool
    ) -> None:
        with self._open_unit_of_work(worker) as uow:
            self._held(uow, import_id, claim)
            uow.receipts.add(event_id, self.consumer)
            uow.imports.change(import_id, claimed_by=None, claimed_until=None)
            if is_done:
                uow.imports.count_again(import_id)
                self._end(uow, uow.imports.get(import_id))
            else:
                ask_worker(uow, self.event_type, import_id)
            uow.commit()

    def _fail(
        self,
        worker: ActorContext,
        event_id: UUID,
        import_id: UUID,
        claim: str,
        problem: ImportProblem,
    ) -> None:
        logger.warning(
            "import failed", extra={"import_id": str(import_id), "problem": problem.value}
        )
        with self._open_unit_of_work(worker) as uow:
            try:
                self._held(uow, import_id, claim)
            except _ClaimLostError:
                return
            uow.receipts.add(event_id, self.consumer)
            uow.imports.count_again(import_id)
            uow.imports.change(
                import_id,
                status=ImportStatus.FAILED,
                problem=problem,
                ended_at=datetime.now(UTC),
                claimed_by=None,
                claimed_until=None,
            )
            uow.audit.record(
                action="import.failed",
                resource_type=IMPORT,
                resource_id=import_id,
                code=problem.value,
            )
            uow.commit()


class ValidateImport(_WorksOnImport):
    """Finds out what each row would do. It changes no setup data.

    It needs no permission because only a worker calls it, for an event that ``CreateImport``
    has saved.
    """

    consumer = "validate_import"
    event_type = CHECK_EVENT
    statuses = BEING_CHECKED
    status = ImportStatus.VALIDATING

    def __init__(
        self, open_unit_of_work: UnitOfWorkFactory, storage: FileStorage, *, expiry_days: int
    ) -> None:
        super().__init__(open_unit_of_work)
        self._storage = storage
        self._expiry = timedelta(days=expiry_days)

    def execute(self, event_id: UUID, organization_id: UUID, import_id: UUID) -> None:
        self._run(event_id, organization_id, import_id)

    def _batches(self, worker: ActorContext, job: ImportRecord, claim: str) -> Iterator[None]:
        try:
            content = self._storage.read(job.storage_key)
        except FileMissingError:
            raise _ImportFailedError(ImportProblem.FILE_MISSING) from None
        table = read_table(
            content, columns=column_names(job.type), required=required_columns(job.type)
        )
        with self._open_unit_of_work(worker) as uow:
            done = uow.imports.last_row_number(job.id)
        left = [row for row in read_rows(job.type, table) if row.number > done]
        for batch in batched(left, BATCH, strict=False):
            checked = [self._check(worker, job.type, row) for row in batch]
            self._save_progress(worker, job.id, claim, *checked)
            yield

    def _check(self, worker: ActorContext, import_type: ImportType, row: ReadRow) -> CheckedRow:
        def rehearse(uow: UnitOfWork) -> CheckedRow:
            """Nobody commits this."""
            state = row.row.state(uow)
            result = row.row.save(uow)
            return CheckedRow(
                number=row.number,
                key=row.row.key,
                action=_ACTIONS[result.change],
                cells=row.cells,
                errors=(),
                warnings=_with(row.warnings, result.warnings),
                target_state=state,
            )

        errors = row.errors
        if not errors:
            found = self._one_row(worker, import_type, rehearse)
            if isinstance(found, CheckedRow):
                return found
            errors = (found,)
        return CheckedRow(
            number=row.number,
            key=row.row.key,
            action=RowAction.ERROR,
            cells=row.cells,
            errors=errors,
            warnings=row.warnings,
            target_state=None,
        )

    def _end(self, uow: UnitOfWork, job: ImportRecord) -> None:
        now = datetime.now(UTC)
        uow.imports.change(
            job.id,
            status=ImportStatus.VALIDATED,
            validated_at=now,
            expires_at=now + self._expiry,
        )


_ACTIONS = {
    Change.CREATED: RowAction.CREATE,
    Change.UPDATED: RowAction.UPDATE,
    Change.UNCHANGED: RowAction.UNCHANGED,
}


def _with(known: Sequence[RowProblem], codes: Sequence[str]) -> tuple[RowProblem, ...]:
    """Each warning once."""
    found = {problem.code: problem for problem in known}
    return tuple((found | {code: warning(code) for code in codes}).values())


class ApplyImport(_WorksOnImport):
    """Saves the rows that the admin has confirmed, with the same functions as the screens.

    It works in the name of that admin. Before each batch it looks again whether they still are
    one, so it takes no actor and checks ``setup:manage`` itself.
    """

    consumer = "commit_import"
    event_type = APPLY_EVENT
    statuses = frozenset({ImportStatus.COMMITTING})
    status = ImportStatus.COMMITTING

    def __init__(self, open_unit_of_work: UnitOfWorkFactory, directory: IdentityDirectory) -> None:
        super().__init__(open_unit_of_work)
        self._directory = directory

    def execute(self, event_id: UUID, organization_id: UUID, import_id: UUID) -> None:
        self._run(event_id, organization_id, import_id)

    def _batches(self, worker: ActorContext, job: ImportRecord, claim: str) -> Iterator[None]:
        while True:
            admin = self._admin(worker.organization_id, job)
            with self._open_unit_of_work(worker) as uow:
                numbers = uow.imports.rows_to_apply(job.id, limit=BATCH)
            if not numbers:
                return
            for number in numbers:
                self._apply(worker, admin, job, number)
            self._save_progress(worker, job.id, claim)
            yield

    def _admin(self, organization_id: UUID, job: ImportRecord) -> ActorContext:
        user_id = job.committed_by_user_id
        person = None if user_id is None else self._directory.find_person_by_id(user_id)
        try:
            if person is None or person.status is not UserStatus.ACTIVE:
                raise PermissionDeniedError()
            # The request ID connects the audit events of the records with this import.
            actor = build_actor(person, str(organization_id), request_id=f"import-{job.id}")
            actor.require(Permission.SETUP_MANAGE)
        except PermissionDeniedError:
            raise _ImportFailedError(ImportProblem.NOT_AN_ADMIN) from None
        return replace(actor, source=ActionSource.WORKER)

    def _apply(
        self, worker: ActorContext, admin: ActorContext, job: ImportRecord, number: int
    ) -> None:
        def save(uow: UnitOfWork) -> None:
            saved = uow.imports.lock_row_to_apply(job.id, number)
            if saved is None:
                return
            row = read_row(job.type, saved.cells)
            state = row.state(uow)
            result = row.save(uow)
            if state != saved.target_state and result.change is not Change.UNCHANGED:
                raise ChangedSincePreviewError()
            uow.imports.row_applied(
                job.id,
                number,
                action=_ACTIONS[result.change],
                record_id=result.id,
                warnings=_with(saved.warnings, result.warnings),
                now=datetime.now(UTC),
            )
            uow.commit()

        problem = self._one_row(admin, job.type, save)
        if problem is None:
            return
        with self._open_unit_of_work(worker) as uow:
            if uow.imports.lock_row_to_apply(job.id, number) is not None:
                uow.imports.row_failed(job.id, number, problem)
                uow.commit()

    def _end(self, uow: UnitOfWork, job: ImportRecord) -> None:
        errors = job.counts.error
        uow.imports.change(
            job.id,
            status=ImportStatus.COMPLETED_WITH_ERRORS if errors else ImportStatus.COMPLETED,
            ended_at=datetime.now(UTC),
        )
        uow.audit.record(
            action="import.committed",
            resource_type=IMPORT,
            resource_id=job.id,
            changes={
                "type": job.type,
                "created": job.counts.create,
                "updated": job.counts.update,
                "errors": errors,
            },
        )


# --- Regularly ----------------------------------------------------------------------------


class _LooksAtImports:
    def __init__(self, directory: ImportDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def _each(
        self,
        find: Callable[[], Sequence[ImportRef]],
        change: Callable[[UnitOfWork, ImportRecord], bool],
    ) -> int:
        """Each in its own transaction. Ends when nothing new is found."""
        seen: set[UUID] = set()
        changed = 0
        while found := [row for row in find() if row.id not in seen]:
            for reference in found:
                seen.add(reference.id)
                with self._open_unit_of_work(import_worker(reference.organization_id)) as uow:
                    if change(uow, uow.imports.lock(reference.id)):
                        uow.commit()
                        changed += 1
        return changed


class ExpireImports(_LooksAtImports):
    """Ends checked imports that nobody confirmed in time. The screens show it before.

    It needs no permission because only the scheduler calls it.
    """

    def execute(self, *, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)

        def expire(uow: UnitOfWork, job: ImportRecord) -> bool:
            # Confirmed or cancelled since it was found.
            if (
                job.status is not ImportStatus.VALIDATED
                or job.expires_at is None
                or job.expires_at > now
            ):
                return False
            uow.imports.change(job.id, status=ImportStatus.EXPIRED, ended_at=now)
            uow.audit.record(action="import.expired", resource_type=IMPORT, resource_id=job.id)
            return True

        return self._each(lambda: self._directory.overdue(now=now, limit=FOUND_AT_ONCE), expire)


class ResumeImports(_LooksAtImports):
    """Asks again for imports that wait for a worker, but that no event will start.

    For example when the queue lost its messages. It needs no permission because only the
    scheduler calls it.
    """

    def execute(self, *, now: datetime | None = None) -> int:
        before = (now or datetime.now(UTC)) - FORGOTTEN_AFTER

        def resume(uow: UnitOfWork, job: ImportRecord) -> bool:
            if job.status not in AT_WORK:
                return False
            ask_worker(uow, CHECK_EVENT if job.status in BEING_CHECKED else APPLY_EVENT, job.id)
            return True

        return self._each(
            lambda: self._directory.forgotten(before=before, limit=FOUND_AT_ONCE), resume
        )


class PurgeImports(_LooksAtImports):
    """Deletes the file and the rows some time after the end. The counts stay (Doc 11 §17.2).

    It needs no permission because only the scheduler calls it.
    """

    def __init__(
        self,
        directory: ImportDirectory,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        *,
        retention_days: int,
    ) -> None:
        super().__init__(directory, open_unit_of_work)
        self._storage = storage
        self._retention = timedelta(days=retention_days)

    def execute(self, *, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)

        def purge(uow: UnitOfWork, job: ImportRecord) -> bool:
            if job.ended_at is None or job.purged_at is not None:
                return False
            # Before the commit: if this fails, the next run finds the import again.
            self._storage.delete(job.storage_key)
            uow.imports.delete_rows(job.id)
            uow.imports.change(job.id, purged_at=now, file_name=FILE_NAME_GONE)
            uow.audit.record(action="import.purged", resource_type=IMPORT, resource_id=job.id)
            return True

        ended_before = now - self._retention
        return self._each(
            lambda: self._directory.to_purge(ended_before=ended_before, limit=FOUND_AT_ONCE), purge
        )
