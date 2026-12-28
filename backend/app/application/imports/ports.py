"""Persistence that the CSV imports need (Doc 03 §4.17)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.paging import Page
from app.domain.setup.imports import ImportProblem, ImportStatus, ImportType, RowAction


@dataclass(frozen=True, slots=True, kw_only=True)
class RowProblem:
    """An error or a warning. The message is for the admin."""

    code: str
    column: str | None
    message: str


@dataclass(frozen=True, slots=True, kw_only=True)
class NewImport:
    type: ImportType
    # Only to show it. It is never a path.
    file_name: str
    storage_key: str
    checksum_sha256: str
    size_bytes: int
    total_rows: int
    created_by_user_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportCounts:
    total: int
    create: int
    update: int
    unchanged: int
    warning: int
    error: int
    # Of the created and updated ones, how many are saved already.
    applied: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportRecord:
    id: UUID
    type: ImportType
    status: ImportStatus
    file_name: str
    storage_key: str
    counts: ImportCounts
    problem: ImportProblem | None
    created_by: str
    created_at: datetime
    expires_at: datetime | None
    committed_by_user_id: UUID | None
    ended_at: datetime | None
    purged_at: datetime | None
    # The worker that has it, and how long nobody else may.
    claimed_by: str | None
    claimed_until: datetime | None
    # How often a worker has started since the last progress.
    attempts: int
    version: int


@dataclass(frozen=True, slots=True, kw_only=True)
class CheckedRow:
    """What the check found out about one row."""

    number: int
    key: str
    action: RowAction
    cells: Mapping[str, str]
    errors: Sequence[RowProblem]
    warnings: Sequence[RowProblem]
    # How the record was at that time. None: it did not exist.
    target_state: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class RowView:
    id: UUID
    number: int
    key: str
    action: RowAction
    applied: bool
    errors: Sequence[RowProblem]
    warnings: Sequence[RowProblem]


class ImportRepository(Protocol):
    def created_since(self, since: datetime) -> Sequence[datetime]:
        """Until the transaction ends, nobody else in this organization can upload or confirm
        an import, so the answer stays true."""
        ...

    def is_committing(self, import_type: ImportType) -> bool:
        """Takes the same lock as ``created_since``."""
        ...

    def add(self, new: NewImport) -> UUID: ...

    def get(self, import_id: UUID) -> ImportRecord: ...

    def lock(self, import_id: UUID) -> ImportRecord: ...

    def list(self, page: Page, *, import_type: ImportType | None) -> Sequence[ImportRecord]:
        """The newest first."""
        ...

    def change(self, import_id: UUID, **values: object) -> None: ...

    def count_again(self, import_id: UUID) -> None:
        """Set the counts to what the rows say."""
        ...

    # --- Rows -----------------------------------------------------------------------------

    def rows(
        self, import_id: UUID, page: Page, *, action: RowAction | None
    ) -> Sequence[RowView]: ...

    def last_row_number(self, import_id: UUID) -> int:
        """0: no row was checked yet."""
        ...

    def add_rows(self, import_id: UUID, rows: Sequence[CheckedRow]) -> None: ...

    def rows_to_apply(self, import_id: UUID, *, limit: int) -> Sequence[int]:
        """Their numbers."""
        ...

    def lock_row_to_apply(self, import_id: UUID, number: int) -> CheckedRow | None:
        """None: somebody else has applied it."""
        ...

    def row_applied(
        self,
        import_id: UUID,
        number: int,
        *,
        action: RowAction,
        record_id: UUID,
        warnings: Sequence[RowProblem],
        now: datetime,
    ) -> None: ...

    def row_failed(self, import_id: UUID, number: int, problem: RowProblem) -> None: ...

    def rows_with_errors(self, import_id: UUID) -> Sequence[CheckedRow]: ...

    def delete_rows(self, import_id: UUID) -> None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportRef:
    id: UUID
    organization_id: UUID


class ImportDirectory(Protocol):
    """Finds imports of all organizations that a regular job has to look at. Only their IDs."""

    def overdue(self, *, now: datetime, limit: int) -> Sequence[ImportRef]:
        """Checked, but not confirmed in time, and not marked as expired yet."""
        ...

    def forgotten(self, *, before: datetime, limit: int) -> Sequence[ImportRef]:
        """A worker should have them since ``before``, and no event will ask for it."""
        ...

    def to_purge(self, *, ended_before: datetime, limit: int) -> Sequence[ImportRef]: ...
