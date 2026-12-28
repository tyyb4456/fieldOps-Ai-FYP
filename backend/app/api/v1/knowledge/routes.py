"""Documents of the knowledge base, for admins (Doc 09 §14.1, §14.2)."""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit
from app.api.v1.errors import ErrorResponse
from app.api.v1.files.routes import FILE_RESPONSES, FileResponse, download
from app.api.v1.knowledge.form import NewDocumentForm, NewVersionForm, form_body
from app.api.v1.knowledge.schemas import (
    DocumentDetails,
    DocumentOut,
    DocumentPage,
    DocumentUpdate,
    DocumentUploaded,
    KnowledgeSearchOut,
    KnowledgeSearchRequest,
    OperationOut,
    PublishRequest,
    RevokeRequest,
    VersionDetails,
    VersionTextOut,
)
from app.application.files import FileStorage
from app.application.knowledge.consult import OpenDocument, SearchKnowledge
from app.application.knowledge.manage import (
    AddDocumentVersion,
    ChangeDocument,
    CheckVersionAgain,
    DeleteVersionFile,
    DocumentFile,
    GetDocument,
    GetOperation,
    GetVersionPage,
    ListDocuments,
    PrepareVersion,
    PublishVersion,
    RegisterDocument,
    RevokeVersion,
)
from app.application.knowledge.registry import DocumentFilter
from app.application.knowledge.retrieval import KnowledgeRetrieval
from app.application.paging import Page
from app.domain.knowledge.documents import (
    MAX_FILE_BYTES,
    MAX_PAGES,
    Audience,
    DocType,
    VersionStatus,
)

logger = logging.getLogger(__name__)

# The body limit lets only the two upload routes have a file of 50 MB.
router = APIRouter(prefix="/knowledge/documents", tags=["knowledge"])
search_router = APIRouter(prefix="/knowledge", tags=["knowledge"])
operations_router = APIRouter(prefix="/operations", tags=["knowledge"])


def _storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


def _per_hour(request: Request) -> int:
    limit: int = request.app.state.settings.documents_per_hour
    return limit


def _retrieval(request: Request) -> KnowledgeRetrieval:
    retrieval: KnowledgeRetrieval = request.app.state.knowledge
    return retrieval


Retrieval = Annotated[KnowledgeRetrieval, Depends(_retrieval)]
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
        VersionStatus | None,
        Query(alias="status", description="Of the newest version or the published one."),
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


@router.patch("/{document_id}")
def change_document(
    document_id: UUID, body: DocumentUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> DocumentOut:
    """Audience, equipment, publisher and language count at once. After a new title, kind or model
    the versions are prepared again, and what is published can be found meanwhile."""
    return DocumentOut.of(ChangeDocument(uow).execute(actor, document_id, body.to_change()))


@router.post("/{document_id}/versions/{version_id}/prepare", status_code=status.HTTP_202_ACCEPTED)
def prepare_document_version(
    document_id: UUID,
    version_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> DocumentUploaded:
    """Once more, for example after a preparation that failed, or before an earlier version is
    published again. Only with `prepare` in `allowed_actions`."""
    prepared = PrepareVersion(uow).execute(
        actor, document_id, version_id, idempotency_key=idempotency_key
    )
    return DocumentUploaded.of(prepared)


@router.get("/{document_id}/versions/{version_id}/text")
def get_document_version_text(
    document_id: UUID,
    version_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    page: Annotated[int, Query(ge=1, le=MAX_PAGES)] = 1,
) -> VersionTextOut:
    """One page of the text, and the pages where something is wrong."""
    return VersionTextOut.of(
        page, GetVersionPage(uow).execute(actor, document_id, version_id, page)
    )


@router.get(
    "/{document_id}/versions/{version_id}/file",
    response_class=FileResponse,
    responses=FILE_RESPONSES,
)
def get_document_version_file(
    document_id: UUID,
    version_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
) -> FileResponse:
    """The document as a PDF, without scripts and attachments. Technicians only get what is
    published, admins every version whose file was checked and is still there."""
    found = OpenDocument(uow, storage).execute(actor, document_id, version_id)
    logger.info(
        "file opened",
        extra={
            "document_id": document_id,
            "version_id": version_id,
            "preview": False,
            "kind": found.content_type,
        },
    )
    return download(found)


@router.post("/{document_id}/versions/{version_id}/publish")
def publish_document_version(
    document_id: UUID,
    version_id: UUID,
    body: PublishRequest,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> DocumentOut:
    """Counts at once, and supersedes the version that was published before. Only with `publish`
    in `allowed_actions`."""
    return DocumentOut.of(
        PublishVersion(uow).execute(
            actor,
            document_id,
            version_id,
            accept_warnings=body.accept_warnings,
            idempotency_key=idempotency_key,
        )
    )


@router.post("/{document_id}/versions/{version_id}/revoke")
def revoke_document_version(
    document_id: UUID,
    version_id: UUID,
    body: RevokeRequest,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> DocumentOut:
    """Nobody finds it any more, at once and for good. The file stays."""
    return DocumentOut.of(
        RevokeVersion(uow).execute(
            actor, document_id, version_id, reason=body.reason, idempotency_key=idempotency_key
        )
    )


@router.delete("/{document_id}/versions/{version_id}/file", status_code=status.HTTP_204_NO_CONTENT)
def delete_document_version_file(
    document_id: UUID,
    version_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
) -> None:
    """The file of a revoked version, and the text that was read from it. The same file can be
    uploaded again after that."""
    DeleteVersionFile(uow, storage).execute(actor, document_id, version_id)


@search_router.post("/search")
def search_knowledge(
    body: KnowledgeSearchRequest,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    retrieval: Retrieval,
) -> KnowledgeSearchOut:
    """The best parts of the published documents, for technicians and admins. It changes nothing;
    it is a `POST` so that no address contains what somebody has asked."""
    return KnowledgeSearchOut.of(
        SearchKnowledge(uow, retrieval).execute(
            actor, body.to_request(), work_order_id=body.work_order_id
        )
    )


@operations_router.get("/{operation_id}")
def get_operation(
    operation_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> OperationOut:
    """How a long operation is going on. So far these are the checks and the preparations of
    documents."""
    return OperationOut.of(GetOperation(uow).execute(actor, operation_id))
