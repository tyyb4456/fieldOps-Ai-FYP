"""Documents of the knowledge base, for admins (Doc 09 §14.1, §14.2)."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit
from app.api.v1.errors import ErrorResponse
from app.api.v1.knowledge.form import NewDocumentForm, NewVersionForm, form_body
from app.api.v1.knowledge.schemas import (
    DocumentDetails,
    DocumentOut,
    DocumentPage,
    DocumentUploaded,
    OperationOut,
    VersionDetails,
)
from app.application.files import FileStorage
from app.application.knowledge.manage import (
    AddDocumentVersion,
    CheckVersionAgain,
    DocumentFile,
    GetDocument,
    GetOperation,
    ListDocuments,
    RegisterDocument,
)
from app.application.knowledge.registry import DocumentFilter
from app.application.paging import Page
from app.domain.knowledge.documents import MAX_FILE_BYTES, Audience, DocType, VersionStatus

# The body limit lets only the two upload routes have a file of 50 MB.
router = APIRouter(prefix="/knowledge/documents", tags=["knowledge"])
operations_router = APIRouter(prefix="/operations", tags=["knowledge"])


def _storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


def _per_hour(request: Request) -> int:
    limit: int = request.app.state.settings.documents_per_hour
    return limit


Storage = Annotated[FileStorage, Depends(_storage)]
PerHour = Annotated[int, Depends(_per_hour)]

_REFUSED_FILES: dict[int | str, dict[str, Any]] = {
    413: {"model": ErrorResponse, "description": "The file is larger than 50 MB."},
    415: {"model": ErrorResponse, "description": "It is not a PDF file."},
}


def _file(form: NewDocumentForm | NewVersionForm) -> DocumentFile:
    return DocumentFile(
        name=form.file.filename or "",
        # One more than allowed is enough to see that it is too large.
        content=form.file.file.read(MAX_FILE_BYTES + 1),
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=_REFUSED_FILES,
    openapi_extra=form_body(DocumentDetails),
)
def register_document(
    form: NewDocumentForm,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> DocumentUploaded:
    """A new document with its first file. The file is in quarantine until a worker has checked
    it, and nobody can search it yet."""
    uploaded = RegisterDocument(uow, storage, per_hour=per_hour).execute(
        form.actor,
        form.details.to_new(),
        _file(form),
        revision=form.details.revision,
        idempotency_key=idempotency_key,
    )
    return DocumentUploaded.of(uploaded)


@router.get("")
def list_documents(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: Annotated[
        str | None, Query(max_length=100, description="A part of the title, publisher, or model.")
    ] = None,
    version_status: Annotated[
        VersionStatus | None, Query(alias="status", description="Of the newest version.")
    ] = None,
    doc_type: DocType | None = None,
    audience: Audience | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> DocumentPage:
    """The newest first."""
    found = ListDocuments(uow).execute(
        actor,
        Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q),
        DocumentFilter(status=version_status, doc_type=doc_type, audience=audience),
    )
    return DocumentPage(
        items=[DocumentOut.of(document) for document in found[:limit]],
        next_cursor=next_cursor(found, limit),
    )


@router.get("/{document_id}")
def get_document(document_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> DocumentOut:
    """With all versions. Ask again while an operation is `queued` or `processing`."""
    return DocumentOut.of(GetDocument(uow).execute(actor, document_id))


@router.post(
    "/{document_id}/versions",
    status_code=status.HTTP_201_CREATED,
    responses=_REFUSED_FILES,
    openapi_extra=form_body(VersionDetails),
)
def add_document_version(
    document_id: UUID,
    form: NewVersionForm,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> DocumentUploaded:
    """A newer file. It changes nothing about the earlier versions."""
    uploaded = AddDocumentVersion(uow, storage, per_hour=per_hour).execute(
        form.actor,
        document_id,
        _file(form),
        revision=form.details.revision,
        idempotency_key=idempotency_key,
    )
    return DocumentUploaded.of(uploaded)


@router.post("/{document_id}/versions/{version_id}/check", status_code=status.HTTP_202_ACCEPTED)
def check_document_version(
    document_id: UUID,
    version_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> DocumentUploaded:
    """Once more, after a check that failed. Only with `check_again` in `allowed_actions`."""
    uploaded = CheckVersionAgain(uow).execute(
        actor, document_id, version_id, idempotency_key=idempotency_key
    )
    return DocumentUploaded.of(uploaded)


@operations_router.get("/{operation_id}")
def get_operation(
    operation_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> OperationOut:
    """How a long operation is going on. So far these are the checks of documents."""
    return OperationOut.of(GetOperation(uow).execute(actor, operation_id))
