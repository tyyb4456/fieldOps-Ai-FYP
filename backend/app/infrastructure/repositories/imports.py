"""CSV imports and their rows."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, delete, exists, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.imports.events import IMPORT
from app.application.imports.ports import (
    CheckedRow,
    ImportCounts,
    ImportRecord,
    ImportRef,
    NewImport,
    RowProblem,
    RowView,
)
from app.application.paging import Page
from app.common.exceptions import NotFoundError
from app.common.types import OutboxStatus
from app.domain.setup.imports import AT_WORK, ImportStatus, ImportType, RowAction
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import ImportJob, ImportRowRecord, OutboxEvent, User
from app.infrastructure.repositories.base import lock_organization
from app.infrastructure.repositories.setup_views import next_rows

_TO_APPLY = (
    ImportRowRecord.action.in_((RowAction.CREATE, RowAction.UPDATE)),
    ImportRowRecord.applied_at.is_(None),
)


class SqlImportRepository:
    """Implements ``app.application.imports.ports.ImportRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def created_since(self, since: datetime) -> int:
        lock_organization(self._session, self._organization_id)
        return (
            self._session.scalar(
                select(func.count())
                .select_from(ImportJob)
                .where(
                    ImportJob.organization_id == self._organization_id,
                    ImportJob.created_at > since,
                )
            )
            or 0
        )

    def is_committing(self, import_type: ImportType) -> bool:
        lock_organization(self._session, self._organization_id)
        found = self._session.scalar(
            select(ImportJob.id).where(
                ImportJob.organization_id == self._organization_id,
                ImportJob.type == import_type,
                ImportJob.status == ImportStatus.COMMITTING,
            )
        )
        return found is not None

    def add(self, new: NewImport) -> UUID:
        job = ImportJob(
            organization_id=self._organization_id,
            type=new.type,
            file_name=new.file_name,
            storage_key=new.storage_key,
            checksum_sha256=new.checksum_sha256,
            size_bytes=new.size_bytes,
            total_count=new.total_rows,
            created_by_user_id=new.created_by_user_id,
        )
        self._session.add(job)
        self._session.flush()
        return job.id

    def get(self, import_id: UUID) -> ImportRecord:
        row = self._session.execute(self._query().where(ImportJob.id == import_id)).one_or_none()
        if row is None:
            raise NotFoundError()
        return _record(*row)

    def lock(self, import_id: UUID) -> ImportRecord:
        self._job(import_id, lock=True)
        return self.get(import_id)

    def list(self, page: Page, *, import_type: ImportType | None) -> Sequence[ImportRecord]:
        statement = next_rows(
            self._query(), page, (ImportJob.created_at, ImportJob.id), newest_first=True
        )
        if import_type is not None:
            statement = statement.where(ImportJob.type == import_type)
        return [_record(*row) for row in self._session.execute(statement)]

    def change(self, import_id: UUID, **values: object) -> None:
        job = self._job(import_id)
        for field, value in values.items():
            setattr(job, field, value)
        self._session.flush()

    def count_again(self, import_id: UUID) -> None:
        row = ImportRowRecord
        conditions = {
            "create_count": row.action == RowAction.CREATE,
            "update_count": row.action == RowAction.UPDATE,
            "unchanged_count": row.action == RowAction.UNCHANGED,
            "error_count": row.action == RowAction.ERROR,
            "warning_count": func.jsonb_array_length(row.warnings) > 0,
            "applied_count": row.applied_at.is_not(None) & (row.action != RowAction.UNCHANGED),
        }
        counts = self._session.execute(
            select(*(func.count().filter(wanted) for wanted in conditions.values())).where(
                *self._of(import_id)
            )
        ).one()
        self.change(import_id, **dict(zip(conditions, counts, strict=True)))

    # --- Rows -----------------------------------------------------------------------------

    def rows(self, import_id: UUID, page: Page, *, action: RowAction | None) -> Sequence[RowView]:
        self._job(import_id)
        statement = next_rows(
            select(ImportRowRecord).where(*self._of(import_id)),
            page,
            (ImportRowRecord.row_number, ImportRowRecord.id),
        )
        if action is not None:
            statement = statement.where(ImportRowRecord.action == action)
        return [
            RowView(
                id=row.id,
                number=row.row_number,
                key=row.natural_key,
                action=row.action,
                applied=row.applied_at is not None,
                errors=_problems(row.errors),
                warnings=_problems(row.warnings),
            )
            for row in self._session.scalars(statement)
        ]

    def last_row_number(self, import_id: UUID) -> int:
        statement = select(func.max(ImportRowRecord.row_number)).where(*self._of(import_id))
        return self._session.scalar(statement) or 0

    def add_rows(self, import_id: UUID, rows: Sequence[CheckedRow]) -> None:
        self._session.add_all(
            ImportRowRecord(
                organization_id=self._organization_id,
                import_job_id=import_id,
                row_number=row.number,
                natural_key=row.key,
                action=row.action,
                warnings=[asdict(problem) for problem in row.warnings],
                errors=[asdict(problem) for problem in row.errors],
                raw_values=dict(row.cells),
                target_state=row.target_state,
            )
            for row in rows
        )
        self._session.flush()

    def rows_to_apply(self, import_id: UUID, *, limit: int) -> Sequence[int]:
        return self._session.scalars(
            select(ImportRowRecord.row_number)
            .where(*self._of(import_id), *_TO_APPLY)
            .order_by(ImportRowRecord.row_number)
            .limit(limit)
        ).all()

    def lock_row_to_apply(self, import_id: UUID, number: int) -> CheckedRow | None:
        row = self._session.scalars(
            select(ImportRowRecord)
            .where(*self._of(import_id), ImportRowRecord.row_number == number, *_TO_APPLY)
            .with_for_update()
        ).one_or_none()
        return None if row is None else _checked(row)

    def row_applied(
        self,
        import_id: UUID,
        number: int,
        *,
        action: RowAction,
        record_id: UUID,
        warnings: Sequence[RowProblem],
        now: datetime,
    ) -> None:
        row = self._row(import_id, number)
        row.action = action
        row.record_id = record_id
        row.warnings = [asdict(problem) for problem in warnings]
        row.applied_at = now
        self._session.flush()

    def row_failed(self, import_id: UUID, number: int, problem: RowProblem) -> None:
        row = self._row(import_id, number)
        row.action = RowAction.ERROR
        row.errors = [asdict(problem)]
        self._session.flush()

    def rows_with_errors(self, import_id: UUID) -> Sequence[CheckedRow]:
        rows = self._session.scalars(
            select(ImportRowRecord)
            .where(*self._of(import_id), ImportRowRecord.action == RowAction.ERROR)
            .order_by(ImportRowRecord.row_number)
        )
        return [_checked(row) for row in rows]

    def delete_rows(self, import_id: UUID) -> None:
        self._session.execute(delete(ImportRowRecord).where(*self._of(import_id)))

    # --- Helpers --------------------------------------------------------------------------

    def _query(self) -> Select[ImportJob, str]:
        return (
            select(ImportJob, User.display_name)
            .join(User, User.id == ImportJob.created_by_user_id)
            .where(ImportJob.organization_id == self._organization_id)
        )

    def _job(self, import_id: UUID, *, lock: bool = False) -> ImportJob:
        statement = select(ImportJob).where(
            ImportJob.organization_id == self._organization_id, ImportJob.id == import_id
        )
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        job = self._session.scalars(statement).one_or_none()
        if job is None:
            raise NotFoundError()
        return job

    def _of(self, import_id: UUID) -> tuple[Any, ...]:
        return (
            ImportRowRecord.organization_id == self._organization_id,
            ImportRowRecord.import_job_id == import_id,
        )

    def _row(self, import_id: UUID, number: int) -> ImportRowRecord:
        statement = select(ImportRowRecord).where(
            *self._of(import_id), ImportRowRecord.row_number == number
        )
        return self._session.scalars(statement).one()


def _problems(saved: Sequence[dict[str, Any]]) -> tuple[RowProblem, ...]:
    return tuple(RowProblem(**problem) for problem in saved)


def _checked(row: ImportRowRecord) -> CheckedRow:
    return CheckedRow(
        number=row.row_number,
        key=row.natural_key,
        action=row.action,
        cells=row.raw_values,
        errors=_problems(row.errors),
        warnings=_problems(row.warnings),
        target_state=row.target_state,
    )


def _record(job: ImportJob, created_by: str) -> ImportRecord:
    return ImportRecord(
        id=job.id,
        type=job.type,
        status=job.status,
        file_name=job.file_name,
        storage_key=job.storage_key,
        counts=ImportCounts(
            total=job.total_count,
            create=job.create_count,
            update=job.update_count,
            unchanged=job.unchanged_count,
            warning=job.warning_count,
            error=job.error_count,
            applied=job.applied_count,
        ),
        problem=job.problem,
        created_by=created_by,
        created_at=job.created_at,
        expires_at=job.expires_at,
        committed_by_user_id=job.committed_by_user_id,
        ended_at=job.ended_at,
        purged_at=job.purged_at,
        claimed_by=job.claimed_by,
        claimed_until=job.claimed_until,
        attempts=job.attempts,
        version=job.version,
    )


class SqlImportDirectory:
    """Implements ``app.application.imports.ports.ImportDirectory``.

    It looks at the imports of all organizations, but gives out nothing except their IDs.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @contextmanager
    def _read(self) -> Iterator[Session]:
        try:
            with self._session_factory() as session:
                yield session
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise

    def _find(self, *conditions: Any, limit: int) -> Sequence[ImportRef]:
        with self._read() as session:
            rows = session.execute(
                select(ImportJob.id, ImportJob.organization_id)
                .where(*conditions)
                .order_by(ImportJob.updated_at, ImportJob.id)
                .limit(limit)
            )
            return [ImportRef(id=row.id, organization_id=row.organization_id) for row in rows]

    def overdue(self, *, now: datetime, limit: int) -> Sequence[ImportRef]:
        return self._find(
            ImportJob.status == ImportStatus.VALIDATED, ImportJob.expires_at <= now, limit=limit
        )

    def forgotten(self, *, before: datetime, limit: int) -> Sequence[ImportRef]:
        has_event = exists().where(
            OutboxEvent.organization_id == ImportJob.organization_id,
            OutboxEvent.aggregate_type == IMPORT,
            OutboxEvent.aggregate_id == ImportJob.id,
            # Its task can still be waiting for a free worker.
            or_(OutboxEvent.status == OutboxStatus.PENDING, OutboxEvent.dispatched_at > before),
        )
        return self._find(
            ImportJob.status.in_(AT_WORK),
            ImportJob.updated_at < before,
            or_(ImportJob.claimed_until.is_(None), ImportJob.claimed_until < before),
            ~has_event,
            limit=limit,
        )

    def to_purge(self, *, ended_before: datetime, limit: int) -> Sequence[ImportRef]:
        return self._find(
            ImportJob.ended_at <= ended_before, ImportJob.purged_at.is_(None), limit=limit
        )
