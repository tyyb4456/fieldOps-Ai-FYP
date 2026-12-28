"""Photos and files: upload in one request, list, and download (ADR 0008, Doc 09 §12.4)."""

import logging
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Request, Response, status

from app.api.dependencies.context import (
    CurrentActor,
    IdempotencyKey,
    SignedInFirst,
    UnitOfWorkFactoryDep,
)
from app.api.v1.errors import ErrorResponse
from app.api.v1.files.schemas import FileForm, FileList, FileOut
from app.application.evidence.read import FileContent, GetFileContent, ListComplaintFiles
from app.application.evidence.upload import FileUpload, UploadComplaintFile, UploadJobFile
from app.application.files import FileStorage
from app.domain.evidence.rules import MAX_FILE_BYTES, ascii_name

logger = logging.getLogger(__name__)

# The body limit lets only the two upload routes be larger than a CSV file.
router = APIRouter(tags=["files"], route_class=SignedInFirst)


def _storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


def _per_hour(request: Request) -> int:
    limit: int = request.app.state.settings.files_per_hour
    return limit


Storage = Annotated[FileStorage, Depends(_storage)]
PerHour = Annotated[int, Depends(_per_hour)]
Upload = Annotated[FileForm, Form(media_type="multipart/form-data")]

_REFUSED_FILES: dict[int | str, dict[str, Any]] = {
    413: {"model": ErrorResponse, "description": "The file is larger than 10 MB."},
    415: {"model": ErrorResponse, "description": "Not a JPEG, PNG, WebP, or PDF file."},
}
FILE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {
            "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
            "image/png": {"schema": {"type": "string", "format": "binary"}},
            "image/webp": {"schema": {"type": "string", "format": "binary"}},
            "application/pdf": {"schema": {"type": "string", "format": "binary"}},
        },
        "description": "The file, always as a download.",
    }
}


def _upload(form: FileForm) -> FileUpload:
    return FileUpload(
        name=form.file.filename or "",
        # One more than allowed is enough to see that it is too large.
        content=form.file.file.read(MAX_FILE_BYTES + 1),
        description=form.description,
        draft=form.draft,
    )


@router.post(
    "/complaints/{complaint_id}/files",
    status_code=status.HTTP_201_CREATED,
    responses=_REFUSED_FILES,
)
def upload_complaint_file(
    complaint_id: UUID,
    form: Upload,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> FileOut:
    """A customer adds one photo or file. Send the complaint first: a bad connection then
    never loses its text, and each file can be sent again by itself."""
    record = UploadComplaintFile(uow, storage, per_hour=per_hour).execute(
        actor, complaint_id, _upload(form), idempotency_key=idempotency_key
    )
    return FileOut.of(record)


@router.post(
    "/work-orders/{work_order_id}/files",
    status_code=status.HTTP_201_CREATED,
    responses=_REFUSED_FILES,
)
def upload_job_file(
    work_order_id: UUID,
    form: Upload,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> FileOut:
    """The technician of the job adds one photo or file while the work is under way."""
    record = UploadJobFile(uow, storage, per_hour=per_hour).execute(
        actor, work_order_id, _upload(form), idempotency_key=idempotency_key
    )
    return FileOut.of(record)


@router.get("/complaints/{complaint_id}/files")
def list_complaint_files(
    complaint_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> FileList:
    """What the reader may see: admins all, technicians the customer's and their own job's,
    customers those from their own side. The oldest first, at most 20. `state` says whether a
    file can be opened."""
    records = ListComplaintFiles(uow).execute(actor, complaint_id)
    return FileList(items=[FileOut.of(record) for record in records])


class FileResponse(Response):
    """It has no media type here. Otherwise the errors of this route would be shown as files."""


@router.get("/files/{file_id}/content", response_class=FileResponse, responses=FILE_RESPONSES)
def get_file_content(
    file_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    storage: Storage,
    preview: bool = False,
) -> FileResponse:
    """Only through this route, after the same check as the list. There is no public link.
    A file that has not passed the virus check gives `409 FILE_NOT_READY`."""
    found = GetFileContent(uow, storage).execute(actor, file_id, preview=preview)
    # Who it was is in the line already (ADR 0016). It is no matter of the audit.
    logger.info(
        "file opened", extra={"file_id": file_id, "preview": preview, "kind": found.content_type}
    )
    return download(found)


def download(found: FileContent) -> FileResponse:
    return FileResponse(
        found.content,
        media_type=found.content_type,
        headers={
            # Never shown inside our pages, so a PDF cannot run anything there.
            "Content-Disposition": (
                f'attachment; filename="{ascii_name(found.file_name)}";'
                f" filename*=UTF-8''{quote(found.file_name, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        },
    )
