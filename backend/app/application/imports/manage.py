"""What an admin does with CSV imports (Doc 09 §26.6). A worker checks and applies them."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import ClassVar
from uuid import UUID, uuid4

from app.application.context import ActorContext
from app.application.files import FileStorage
from app.application.imports.events import APPLY_EVENT, CHECK_EVENT, IMPORT, ask_worker
from app.application.imports.ports import ImportRecord, NewImport, RowView
from app.application.imports.rows import column_names, example_row, required_columns
from app.application.imports.table import ERROR_COLUMNS, SAVE_AS, read_table, write_table
from app.application.limits import check_hourly
from app.application.paging import Page
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.setup.common import SetupUseCase
from app.application.setup.read import SetupReader
from app.common.exceptions import (
    AppError,
    FileTypeNotAllowedError,
    ImportInProgressError,
    ImportNotValidatedError,
    InvalidTransitionError,
    NotFoundError,
    ServiceUnavailableError,
    StaleVersionError,
)
from app.domain.setup.imports import (
    IMPORTS_PER_HOUR,
    ImportAction,
    ImportStatus,
    ImportType,
    RowAction,
    import_actions,
    import_state,
)

logger = logging.getLogger(__name__)

_HOUR = timedelta(hours=1)
_MAX_FILE_NAME = 200
# Windows calls a CSV file this when Excel is installed, and some browsers say nothing.
_CONTENT_TYPES = frozenset(
    {
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
        "",
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportView:
    record: ImportRecord
    state: ImportStatus
    actions: Sequence[ImportAction]


def describe(actor: ActorContext, record: ImportRecord) -> ImportView:
    state = import_state(record.status, record.expires_at, now=datetime.now(UTC))
    actions = import_actions(
        state,
        changes=record.counts.create + record.counts.update,
        errors=record.counts.error,
        purged=record.purged_at is not None,
    )
    if Permission.SETUP_MANAGE not in actor.permissions:
        actions = tuple(action for action in actions if action is ImportAction.DOWNLOAD_ERRORS)
    return ImportView(record=record, state=state, actions=actions)


@dataclass(frozen=True, slots=True, kw_only=True)
class UploadedFile:
    # Both as the browser says. The content decides.
    name: str
    content_type: str | None
    content: bytes


def _shown_name(name: str) -> str:
    """Only the last part of a path, without characters that nobody can see."""
    last = name.replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(sign for sign in last if sign.isprintable()).strip()[:_MAX_FILE_NAME]


class CreateImport:
    """Keeps the file and asks a worker to check it. What is wrong with the file as a whole is
    said at once. No setup data changes before somebody confirms."""

    required_permission: ClassVar[Permission] = Permission.SETUP_MANAGE

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        *,
        per_hour: int = IMPORTS_PER_HOUR,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage
        self._per_hour = per_hour

    def execute(
        self,
        actor: ActorContext,
        import_type: ImportType,
        file: UploadedFile,
        *,
        idempotency_key: str,
    ) -> UUID:
        actor.require(self.required_permission)
        name = _shown_name(file.name)
        content_type = (file.content_type or "").split(";")[0].strip().lower()
        if not name.lower().endswith(".csv") or content_type not in _CONTENT_TYPES:
            raise FileTypeNotAllowedError(f"Only CSV files can be imported. {SAVE_AS}")
        table = read_table(
            file.content,
            columns=column_names(import_type),
            required=required_columns(import_type),
        )
        new = NewImport(
            type=import_type,
            file_name=name,
            storage_key=f"imports/{actor.organization_id}/{uuid4()}.csv",
            checksum_sha256=sha256(file.content).hexdigest(),
            size_bytes=len(file.content),
            total_rows=len(table),
            created_by_user_id=actor.user_id,
        )
        # Not inside the transaction, because a storage can be slow.
        self._storage.save(new.storage_key, file.content)
        try:
            with self._open_unit_of_work(actor) as uow:
                import_id, is_new = self._create(uow, new, idempotency_key)
                uow.commit()
        except ServiceUnavailableError:
            # Nobody knows whether the import was saved, so its file has to stay.
            raise
        except Exception:
            self._forget(new.storage_key)
            raise
        if not is_new:
            self._forget(new.storage_key)
        return import_id

    def _create(self, uow: UnitOfWork, new: NewImport, key: str) -> tuple[UUID, bool]:
        operation = "import.create"
        earlier = uow.idempotency.begin(
            operation=operation,
            key=key,
            request={"type": new.type, "file_name": new.file_name, "sha256": new.checksum_sha256},
        )
        if earlier is not None and earlier.resource_id is not None:
            return earlier.resource_id, False
        now = datetime.now(UTC)
        check_hourly(
            uow.imports.created_since(now - _HOUR),
            self._per_hour,
            "Too many imports in one hour.",
            now=now,
        )
        import_id = uow.imports.add(new)
        uow.audit.record(
            action="import.uploaded",
            resource_type=IMPORT,
            resource_id=import_id,
            changes={"type": new.type, "rows": new.total_rows, "sha256": new.checksum_sha256},
        )
        ask_worker(uow, CHECK_EVENT, import_id)
        uow.idempotency.complete(operation=operation, key=key, resource_id=import_id, result={})
        return import_id, True

    def _forget(self, storage_key: str) -> None:
        """A file that no import points to. The answer to the person does not depend on it."""
        try:
            self._storage.delete(storage_key)
        except AppError:
            logger.warning("a file without an import was not deleted")


class CommitImport(SetupUseCase):
    """The admin has seen the preview and confirms it. The worker applies it in their name."""

    def execute(
        self,
        actor: ActorContext,
        import_id: UUID,
        *,
        expected_version: int,
        idempotency_key: str,
    ) -> None:
        actor.require(self.required_permission)
        operation = "import.commit"
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=operation,
                key=idempotency_key,
                request={"import_id": import_id, "expected_version": expected_version},
            )
            if earlier is not None:
                return
            # First, because everybody takes this lock before any other.
            is_committing = uow.imports.is_committing(uow.imports.get(import_id).type)
            view = describe(actor, uow.imports.lock(import_id))
            if ImportAction.COMMIT not in view.actions:
                nothing = view.state is ImportStatus.VALIDATED
                raise ImportNotValidatedError(
                    "There is nothing to apply in this file." if nothing else None,
                    details={"current_status": view.state},
                )
            if view.record.version != expected_version:
                raise StaleVersionError(details={"current_version": view.record.version})
            if is_committing:
                raise ImportInProgressError()
            uow.imports.change(
                import_id,
                status=ImportStatus.COMMITTING,
                committed_by_user_id=actor.user_id,
                committed_at=datetime.now(UTC),
            )
            uow.audit.record(action="import.confirmed", resource_type=IMPORT, resource_id=import_id)
            ask_worker(uow, APPLY_EVENT, import_id)
            uow.idempotency.complete(
                operation=operation, key=idempotency_key, resource_id=import_id, result={}
            )
            uow.commit()


class CancelImport(SetupUseCase):
    """Only before the apply starts. Afterwards, some rows would be saved and others not."""

    def execute(self, actor: ActorContext, import_id: UUID, *, idempotency_key: str) -> None:
        actor.require(self.required_permission)
        operation = "import.cancel"
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=operation, key=idempotency_key, request={"import_id": import_id}
            )
            if earlier is not None:
                return
            view = describe(actor, uow.imports.lock(import_id))
            if ImportAction.CANCEL not in view.actions:
                raise InvalidTransitionError(
                    "This import can no longer be cancelled.",
                    details={"current_status": view.state},
                )
            uow.imports.change(
                import_id,
                status=ImportStatus.CANCELLED,
                ended_at=datetime.now(UTC),
                claimed_by=None,
                claimed_until=None,
            )
            uow.audit.record(action="import.cancelled", resource_type=IMPORT, resource_id=import_id)
            uow.idempotency.complete(
                operation=operation, key=idempotency_key, resource_id=import_id, result={}
            )
            uow.commit()


# --- Reading ------------------------------------------------------------------------------


class GetImportTemplate(SetupReader):
    """The header and one example row."""

    def execute(self, actor: ActorContext, import_type: ImportType) -> bytes:
        actor.require(self.required_permission)
        return write_table(column_names(import_type), [example_row(import_type)])


class ListImports(SetupReader):
    def execute(
        self, actor: ActorContext, page: Page, *, import_type: ImportType | None = None
    ) -> Sequence[ImportView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            found = uow.imports.list(page, import_type=import_type)
        return [describe(actor, record) for record in found]


class GetImport(SetupReader):
    def execute(self, actor: ActorContext, import_id: UUID) -> ImportView:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return describe(actor, uow.imports.get(import_id))


class ListImportRows(SetupReader):
    """The preview before the confirmation, and the result afterwards."""

    def execute(
        self,
        actor: ActorContext,
        import_id: UUID,
        page: Page,
        *,
        action: RowAction | None = None,
    ) -> Sequence[RowView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.imports.rows(import_id, page, action=action)


@dataclass(frozen=True, slots=True, kw_only=True)
class ErrorsFile:
    import_type: ImportType
    content: bytes


class GetImportErrors(SetupReader):
    """The rows that were not applied, with the reasons. It can be corrected and uploaded."""

    def execute(self, actor: ActorContext, import_id: UUID) -> ErrorsFile:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            view = describe(actor, uow.imports.get(import_id))
            if ImportAction.DOWNLOAD_ERRORS not in view.actions:
                raise NotFoundError()
            rows = uow.imports.rows_with_errors(import_id)
        code, message = ERROR_COLUMNS
        import_type = view.record.type
        return ErrorsFile(
            import_type=import_type,
            content=write_table(
                (*column_names(import_type), *ERROR_COLUMNS),
                [
                    {
                        **row.cells,
                        code: "; ".join(dict.fromkeys(problem.code for problem in row.errors)),
                        message: " ".join(
                            f"{problem.column}: {problem.message}"
                            if problem.column
                            else problem.message
                            for problem in row.errors
                        ),
                    }
                    for row in rows
                ],
            ),
        )
