"""What an admin does with the documents of the knowledge base (Doc 09 §14.1).

A new file goes into quarantine. A worker checks it (``background.py``).
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import ClassVar
from uuid import UUID, uuid4

from app.application.context import ActorContext
from app.application.files import FileStorage
from app.application.knowledge.events import DOCUMENT, VERSION, ask_for_check
from app.application.knowledge.registry import (
    DocumentFilter,
    DocumentRecord,
    JobRecord,
    NewDocument,
    NewVersion,
)
from app.application.paging import Page
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import (
    AppError,
    DuplicateDocumentError,
    FileTooLargeError,
    FileTypeNotAllowedError,
    InvalidInputError,
    InvalidTransitionError,
    RateLimitedError,
    ServiceUnavailableError,
)
from app.domain.evidence.rules import PDF, file_kind, shown_name
from app.domain.knowledge.documents import (
    MAX_FILE_BYTES,
    UPLOADS_PER_HOUR,
    VersionAction,
    each_once,
    version_actions,
)

logger = logging.getLogger(__name__)

_HOUR = timedelta(hours=1)
# Readers find this near the end of every PDF. Its absence means a cut-off file.
_PDF_END = b"%%EOF"


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentFile:
    # As the browser says.
    name: str
    content: bytes


@dataclass(frozen=True, slots=True, kw_only=True)
class Uploaded:
    document_id: UUID
    version_id: UUID
    # The check that now follows.
    operation_id: UUID


def _look_at(content: bytes) -> None:
    """What can be said at once, without opening the file."""
    if len(content) > MAX_FILE_BYTES:
        raise FileTooLargeError("A document can be at most 50 MB.")
    if not content:
        raise InvalidInputError("This file is empty.", details={"field": "file"})
    # The name and what the browser says do not count.
    if file_kind(content) is not PDF:
        raise FileTypeNotAllowedError("Only PDF files can be added.")
    if _PDF_END not in content[-1024:]:
        raise InvalidInputError(
            "This file is not complete. Download or export it again.", details={"field": "file"}
        )


class _KnowledgeUseCase:
    required_permission: ClassVar[Permission] = Permission.KNOWLEDGE_MANAGE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work


class _Upload(_KnowledgeUseCase):
    _operation: ClassVar[str]

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        *,
        per_hour: int = UPLOADS_PER_HOUR,
    ) -> None:
        super().__init__(open_unit_of_work)
        self._storage = storage
        self._per_hour = per_hour

    def _upload(
        self,
        actor: ActorContext,
        file: DocumentFile,
        revision: str | None,
        find_document: Callable[[UnitOfWork], UUID],
        *,
        request: dict[str, object],
        idempotency_key: str,
    ) -> Uploaded:
        if actor.user_id is None:
            raise RuntimeError("only a person uploads a document")
        _look_at(file.content)
        version_id = uuid4()
        new = NewVersion(
            id=version_id,
            revision=revision,
            file_name=shown_name(file.name),
            storage_key=f"knowledge/{actor.organization_id}/{version_id}.pdf",
            checksum_sha256=sha256(file.content).hexdigest(),
            size_bytes=len(file.content),
            uploaded_by_user_id=actor.user_id,
        )
        # Not inside the transaction, because a storage can be slow.
        self._storage.save(new.storage_key, file.content)
        try:
            with self._open_unit_of_work(actor) as uow:
                uploaded = self._save(uow, new, find_document, request, idempotency_key)
                uow.commit()
        except ServiceUnavailableError:
            # Nobody knows whether the version was saved, so its file has to stay.
            raise
        except Exception:
            self._forget(new.storage_key)
            raise
        if uploaded.version_id != version_id:
            self._forget(new.storage_key)
        return uploaded

    def _save(
        self,
        uow: UnitOfWork,
        new: NewVersion,
        find_document: Callable[[UnitOfWork], UUID],
        request: dict[str, object],
        key: str,
    ) -> Uploaded:
        earlier = uow.idempotency.begin(
            operation=self._operation,
            key=key,
            request={
                **request,
                "revision": new.revision,
                "file_name": new.file_name,
                "sha256": new.checksum_sha256,
            },
        )
        if earlier is not None:
            return Uploaded(
                document_id=UUID(str(earlier.result["document_id"])),
                version_id=UUID(str(earlier.result["version_id"])),
                operation_id=UUID(str(earlier.result["operation_id"])),
            )
        if uow.knowledge.uploaded_since(datetime.now(UTC) - _HOUR) >= self._per_hour:
            raise RateLimitedError(
                "Too many documents in one hour. Try again later.", details={"remaining": 0}
            )
        if (same := uow.knowledge.same_file(new.checksum_sha256)) is not None:
            raise DuplicateDocumentError(
                f"This file was uploaded before, as “{same.title}”.",
                details={"document_id": str(same.document_id)},
            )
        document_id = find_document(uow)
        uow.knowledge.add_version(document_id, new)
        job_id = uow.knowledge.add_job(new.id)
        ask_for_check(uow, job_id)
        uow.audit.record(
            action="knowledge.version_uploaded",
            resource_type=VERSION,
            resource_id=new.id,
            changes={"document_id": document_id, "sha256": new.checksum_sha256},
        )
        uploaded = Uploaded(document_id=document_id, version_id=new.id, operation_id=job_id)
        uow.idempotency.complete(
            operation=self._operation,
            key=key,
            resource_id=new.id,
            result={
                "document_id": str(document_id),
                "version_id": str(new.id),
                "operation_id": str(job_id),
            },
        )
        return uploaded

    def _forget(self, storage_key: str) -> None:
        """A file that no version points to. The answer to the person does not depend on it."""
        try:
            self._storage.delete(storage_key)
        except AppError:
            logger.warning("a file without a document was not deleted")


class RegisterDocument(_Upload):
    """A new document, together with the file of its first version."""

    _operation = "knowledge.register"

    def execute(
        self,
        actor: ActorContext,
        new: NewDocument,
        file: DocumentFile,
        *,
        revision: str | None = None,
        idempotency_key: str,
    ) -> Uploaded:
        actor.require(self.required_permission)
        document = replace(new, equipment=each_once(new.equipment))

        def add(uow: UnitOfWork) -> UUID:
            document_id = uow.knowledge.add_document(document)
            uow.audit.record(
                action="knowledge.document_registered",
                resource_type=DOCUMENT,
                resource_id=document_id,
                changes={"doc_type": document.doc_type, "audience": document.audience},
            )
            return document_id

        return self._upload(
            actor,
            file,
            revision,
            add,
            request={
                "title": document.title,
                "doc_type": document.doc_type,
                "audience": document.audience,
                "publisher": document.publisher,
                "language": document.language,
                "equipment": [[one.manufacturer, one.model] for one in document.equipment],
            },
            idempotency_key=idempotency_key,
        )


class AddDocumentVersion(_Upload):
    """A newer file of a document. The earlier ones stay as they are."""

    _operation = "knowledge.add_version"

    def execute(
        self,
        actor: ActorContext,
        document_id: UUID,
        file: DocumentFile,
        *,
        revision: str | None = None,
        idempotency_key: str,
    ) -> Uploaded:
        actor.require(self.required_permission)
        return self._upload(
            actor,
            file,
            revision,
            lambda uow: uow.knowledge.get(document_id).id,
            request={"document_id": document_id},
            idempotency_key=idempotency_key,
        )


class CheckVersionAgain(_KnowledgeUseCase):
    """After a check that did not work, for example without a virus scanner."""

    def execute(
        self, actor: ActorContext, document_id: UUID, version_id: UUID, *, idempotency_key: str
    ) -> Uploaded:
        actor.require(self.required_permission)
        operation = "knowledge.check_again"
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=operation,
                key=idempotency_key,
                request={"document_id": document_id, "version_id": version_id},
            )
            if earlier is not None and earlier.resource_id is not None:
                job_id = earlier.resource_id
            else:
                version = uow.knowledge.lock_version(document_id, version_id)
                actions = version_actions(version.status, version.job.status)
                if VersionAction.CHECK_AGAIN not in actions:
                    raise InvalidTransitionError(
                        "This file cannot be checked again now.",
                        details={"current_status": version.status},
                    )
                job_id = uow.knowledge.add_job(version_id)
                ask_for_check(uow, job_id)
                uow.audit.record(
                    action="knowledge.check_requested",
                    resource_type=VERSION,
                    resource_id=version_id,
                )
                uow.idempotency.complete(
                    operation=operation, key=idempotency_key, resource_id=job_id, result={}
                )
                uow.commit()
        return Uploaded(document_id=document_id, version_id=version_id, operation_id=job_id)


# --- Reading ------------------------------------------------------------------------------


class ListDocuments(_KnowledgeUseCase):
    def execute(
        self, actor: ActorContext, page: Page, wanted: DocumentFilter
    ) -> Sequence[DocumentRecord]:
        actor.require(self.required_permission)
        text = (page.text or "").strip() or None
        with self._open_unit_of_work(actor) as uow:
            return uow.knowledge.list(replace(page, text=text), wanted)


class GetDocument(_KnowledgeUseCase):
    def execute(self, actor: ActorContext, document_id: UUID) -> DocumentRecord:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.knowledge.get(document_id)


class GetOperation(_KnowledgeUseCase):
    """So far only the checks of documents are operations."""

    def execute(self, actor: ActorContext, operation_id: UUID) -> JobRecord:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.knowledge.job(operation_id)
