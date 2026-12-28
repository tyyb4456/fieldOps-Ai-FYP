"""CSV imports of setup data (Doc 09 §26.6)."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Query, Request, Response, status

from app.api.dependencies.context import (
    CurrentActor,
    IdempotencyKey,
    SignedInFirst,
    UnitOfWorkFactoryDep,
)
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit
from app.api.v1.errors import ErrorResponse
from app.api.v1.setup.schemas import (
    ImportCommit,
    ImportForm,
    ImportOut,
    ImportPage,
    ImportRowOut,
    ImportRowPage,
    ImportSaved,
)
from app.application.files import FileStorage
from app.application.imports.manage import (
    CancelImport,
    CommitImport,
    CreateImport,
    GetImport,
    GetImportErrors,
    GetImportTemplate,
    ListImportRows,
    ListImports,
    UploadedFile,
)
from app.application.paging import Page
from app.domain.setup.imports import MAX_FILE_BYTES, ImportType, RowAction

router = APIRouter(prefix="/admin/imports", tags=["setup"], route_class=SignedInFirst)


def _per_hour(request: Request) -> int:
    limit: int = request.app.state.settings.imports_per_hour
    return limit


def _storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


PerHour = Annotated[int, Depends(_per_hour)]
Storage = Annotated[FileStorage, Depends(_storage)]

_CSV: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/csv": {"schema": {"type": "string"}}}, "description": "A CSV file."}
}
_REFUSED_FILES: dict[int | str, dict[str, Any]] = {
    413: {"model": ErrorResponse, "description": "The file is too large."},
    415: {"model": ErrorResponse, "description": "It is not a CSV file."},
}


class CsvResponse(Response):
    """It has no media type here. Otherwise the errors of these routes would be shown as CSV."""


def _csv(content: bytes, name: str) -> CsvResponse:
    return CsvResponse(
        content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.csv"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/templates/{import_type}", response_class=CsvResponse, responses=_CSV)
def get_import_template(
    import_type: ImportType, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> CsvResponse:
    """The header and one example row."""
    return _csv(GetImportTemplate(uow).execute(actor, import_type), import_type.value)


@router.get("")
def list_imports(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    import_type: Annotated[ImportType | None, Query(alias="type")] = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> ImportPage:
    """The newest first."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1)
    views = ListImports(uow).execute(actor, page, import_type=import_type)
    return ImportPage(
        items=[ImportOut.of(view) for view in views[:limit]],
        next_cursor=next_cursor([view.record for view in views], limit),
    )


@router.post("", status_code=status.HTTP_201_CREATED, responses=_REFUSED_FILES)
def create_import(
    form: Annotated[ImportForm, Form(media_type="multipart/form-data")],
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> ImportSaved:
    """Upload a file. It is checked in the background, and nothing changes before `commit`."""
    import_id = CreateImport(uow, storage, per_hour=per_hour).execute(
        actor,
        form.type,
        UploadedFile(
            name=form.file.filename or "",
            content_type=form.file.content_type,
            # One more than allowed is enough to see that it is too large.
            content=form.file.file.read(MAX_FILE_BYTES + 1),
        ),
        idempotency_key=idempotency_key,
    )
    return ImportSaved(import_id=import_id)


@router.get("/{import_id}")
def get_import(import_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> ImportOut:
    """Ask again while the status is `uploaded`, `validating`, or `committing`."""
    return ImportOut.of(GetImport(uow).execute(actor, import_id))


@router.get("/{import_id}/rows")
def list_import_rows(
    import_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    action: RowAction | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> ImportRowPage:
    """In the order of the file. They are deleted some time after the import has ended."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1)
    rows = ListImportRows(uow).execute(actor, import_id, page, action=action)
    return ImportRowPage(
        items=[ImportRowOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.get("/{import_id}/errors.csv", response_class=CsvResponse, responses=_CSV)
def get_import_errors(
    import_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> CsvResponse:
    """Only the rows with errors, and why. It can be corrected and uploaded as it is."""
    found = GetImportErrors(uow).execute(actor, import_id)
    return _csv(found.content, f"{found.import_type.value}-errors")


@router.post("/{import_id}/commit", status_code=status.HTTP_202_ACCEPTED)
def commit_import(
    import_id: UUID,
    body: ImportCommit,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> ImportSaved:
    """Apply the rows without errors. A worker does it in the name of this person."""
    CommitImport(uow).execute(
        actor, import_id, expected_version=body.expected_version, idempotency_key=idempotency_key
    )
    return ImportSaved(import_id=import_id)


@router.post("/{import_id}/cancel")
def cancel_import(
    import_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> ImportSaved:
    """Possible until somebody confirms it."""
    CancelImport(uow).execute(actor, import_id, idempotency_key=idempotency_key)
    return ImportSaved(import_id=import_id)
