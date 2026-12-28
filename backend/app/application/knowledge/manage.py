"""What an admin does with the documents of the knowledge base (Doc 09 §14.1).

A new file goes into quarantine. A worker checks it (``background.py``).
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import ClassVar
from uuid import UUID, uuid4

from app.application.context import ActorContext
from app.application.files import FileStorage
from app.application.knowledge.events import DOCUMENT, VERSION, add_job
from app.application.knowledge.originals import delete_files
from app.application.knowledge.registry import (
    DocumentFilter,
    DocumentRecord,
    JobRecord,
    NewDocument,
    NewVersion,
    ReadPage,
    VersionRecord,
)
from app.application.limits import check_hourly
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
    NotFoundError,
    ServiceUnavailableError,
    StaleVersionError,
    WarningsNotAcceptedError,
)
from app.domain.evidence.rules import PDF, file_kind, shown_name
from app.domain.knowledge.documents import (
    MAX_FILE_BYTES,
    UPLOADS_PER_HOUR,
    Audience,
    DocType,
    Equipment,
    JobKind,
    PageProblem,
    VersionAction,
    VersionStatus,
    each_once,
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
    # The job that now follows.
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
        now = datetime.now(UTC)
        check_hourly(
            uow.knowledge.uploaded_since(now - _HOUR),
            self._per_hour,
            "Too many documents in one hour.",
            now=now,
        )
        if (same := uow.knowledge.same_file(new.checksum_sha256)) is not None:
            raise DuplicateDocumentError(
                f"This file was uploaded before, as “{same.title}”.",
                details={"document_id": str(same.document_id)},
            )
        document_id = find_document(uow)
        uow.knowledge.add_version(document_id, new)
        job_id = add_job(uow, new.id, JobKind.CHECK)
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


class _NewJob(_KnowledgeUseCase):
    """A click that starts a job for a version."""

    _operation: ClassVar[str]
    _action: ClassVar[VersionAction]
    _kind: ClassVar[JobKind]
    _audit: ClassVar[str]
    _refusal: ClassVar[str]

    def execute(
        self, actor: ActorContext, document_id: UUID, version_id: UUID, *, idempotency_key: str
    ) -> Uploaded:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"document_id": document_id, "version_id": version_id},
            )
            if earlier is not None and earlier.resource_id is not None:
                job_id = earlier.resource_id
            else:
                version = uow.knowledge.lock_version(document_id, version_id)
                _require(version, self._action, self._refusal)
                if self._kind is JobKind.PREPARE:
                    uow.knowledge.forget_unread_pages(version_id)
                job_id = add_job(uow, version_id, self._kind)
                uow.audit.record(action=self._audit, resource_type=VERSION, resource_id=version_id)
                uow.idempotency.complete(
                    operation=self._operation, key=idempotency_key, resource_id=job_id, result={}
                )
                uow.commit()
        return Uploaded(document_id=document_id, version_id=version_id, operation_id=job_id)


def _require(version: VersionRecord, action: VersionAction, message: str) -> None:
    if action not in version.actions:
        raise InvalidTransitionError(message, details={"current_status": version.status})


class CheckVersionAgain(_NewJob):
    """After a check that did not work, for example without a virus scanner."""

    _operation = "knowledge.check_again"
    _action = VersionAction.CHECK_AGAIN
    _kind = JobKind.CHECK
    _audit = "knowledge.check_requested"
    _refusal = "This file cannot be checked again now."


class PrepareVersion(_NewJob):
    """Cuts and embeds the text again. Pages that were read before are not read again, and what
    can be found now stays until the new chunks are complete."""

    _operation = "knowledge.prepare"
    _action = VersionAction.PREPARE
    _kind = JobKind.PREPARE
    _audit = "knowledge.preparation_requested"
    _refusal = "This version cannot be prepared now."


# --- Publishing ---------------------------------------------------------------------------


class PublishVersion(_KnowledgeUseCase):
    """From this moment the assistants can find it, and no other version of the document."""

    def execute(
        self,
        actor: ActorContext,
        document_id: UUID,
        version_id: UUID,
        *,
        accept_warnings: bool,
        idempotency_key: str,
    ) -> DocumentRecord:
        actor.require(self.required_permission)
        operation = "knowledge.publish"
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=operation,
                key=idempotency_key,
                request={
                    "document_id": document_id,
                    "version_id": version_id,
                    "accept_warnings": accept_warnings,
                },
            )
            if earlier is not None:
                return uow.knowledge.get(document_id)
            document = uow.knowledge.lock_document(document_id)
            version = _version_of(document, version_id)
            _require(version, VersionAction.PUBLISH, "This version cannot be published now.")
            warnings = version.quality.warnings if version.quality else ()
            if warnings and not accept_warnings:
                raise WarningsNotAcceptedError(details={"warnings": list(warnings)})
            now = datetime.now(UTC)
            for other in document.versions:
                if other.status is VersionStatus.PUBLISHED:
                    self._supersede(uow, other, version_id, now)
            uow.knowledge.change_version(
                version_id,
                status=VersionStatus.PUBLISHED,
                published_at=now,
                published_by_user_id=actor.user_id,
                superseded_at=None,
            )
            uow.audit.record(
                action="knowledge.version_published",
                resource_type=VERSION,
                resource_id=version_id,
                changes={"document_id": document_id, "accepted_warnings": list(warnings)},
            )
            uow.idempotency.complete(
                operation=operation, key=idempotency_key, resource_id=version_id, result={}
            )
            found = uow.knowledge.get(document_id)
            uow.commit()
            return found

    @staticmethod
    def _supersede(uow: UnitOfWork, version: VersionRecord, by: UUID, now: datetime) -> None:
        uow.knowledge.cancel_open_job(version.id)
        uow.knowledge.change_version(
            version.id, status=VersionStatus.SUPERSEDED, superseded_at=now, index_job_id=None
        )
        uow.knowledge.delete_chunks(version.id)
        uow.audit.record(
            action="knowledge.version_superseded",
            resource_type=VERSION,
            resource_id=version.id,
            changes={"by": by},
        )


def _version_of(document: DocumentRecord, version_id: UUID) -> VersionRecord:
    for version in document.versions:
        if version.id == version_id:
            return version
    raise NotFoundError()


class RevokeVersion(_KnowledgeUseCase):
    """Nobody finds it any more, from this moment and for good. Its file stays (ADR 0014,
    decision 16)."""

    def execute(
        self,
        actor: ActorContext,
        document_id: UUID,
        version_id: UUID,
        *,
        reason: str,
        idempotency_key: str,
    ) -> DocumentRecord:
        actor.require(self.required_permission)
        operation = "knowledge.revoke"
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=operation,
                key=idempotency_key,
                request={"document_id": document_id, "version_id": version_id, "reason": reason},
            )
            if earlier is not None:
                return uow.knowledge.get(document_id)
            version = uow.knowledge.lock_version(document_id, version_id)
            _require(version, VersionAction.REVOKE, "This version cannot be revoked now.")
            uow.knowledge.cancel_open_job(version_id)
            uow.knowledge.change_version(
                version_id,
                status=VersionStatus.REVOKED,
                revoked_at=datetime.now(UTC),
                revoked_by_user_id=actor.user_id,
                revoke_reason=reason,
                superseded_at=None,
                index_job_id=None,
            )
            uow.knowledge.delete_chunks(version_id)
            uow.audit.record(
                action="knowledge.version_revoked",
                resource_type=VERSION,
                resource_id=version_id,
                reason=reason,
                changes={"was": version.status},
            )
            uow.idempotency.complete(
                operation=operation, key=idempotency_key, resource_id=version_id, result={}
            )
            found = uow.knowledge.get(document_id)
            uow.commit()
            return found


class DeleteVersionFile(_KnowledgeUseCase):
    """Of a revoked version: the file and the text that was read from it. The row stays, so
    everybody can see what there was."""

    def __init__(self, open_unit_of_work: UnitOfWorkFactory, storage: FileStorage) -> None:
        super().__init__(open_unit_of_work)
        self._storage = storage

    def execute(self, actor: ActorContext, document_id: UUID, version_id: UUID) -> None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            version = uow.knowledge.lock_version(document_id, version_id)
            if version.status is VersionStatus.REVOKED and version.file_deleted_at is not None:
                return
            _require(
                version,
                VersionAction.DELETE_FILE,
                "Only the file of a revoked version can be deleted.",
            )
            uow.knowledge.delete_pages(version_id)
            uow.knowledge.change_version(version_id, file_deleted_at=datetime.now(UTC))
            uow.audit.record(
                action="knowledge.file_deleted", resource_type=VERSION, resource_id=version_id
            )
            # Before the commit: if this fails, the admin can try it again.
            delete_files(self._storage, version.storage_key)
            uow.commit()


# --- Details ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentChange:
    """Only what is in ``fields`` changes. ``None`` clears the publisher."""

    expected_version: int
    title: str | None = None
    doc_type: DocType | None = None
    audience: Audience | None = None
    publisher: str | None = None
    language: str | None = None
    equipment: tuple[Equipment, ...] | None = None
    fields: frozenset[str] = frozenset()


class ChangeDocument(_KnowledgeUseCase):
    """Audience, publisher, language and equipment count at once, because a search reads them from
    here. Title and models are also part of the embedded text, and the kind decides how a table of
    contents is recognized: then the versions are prepared again, and what can be found now stays
    until that is done."""

    def execute(
        self, actor: ActorContext, document_id: UUID, change: DocumentChange
    ) -> DocumentRecord:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            before = uow.knowledge.lock_document(document_id)
            if before.version != change.expected_version:
                raise StaleVersionError(details={"current_version": before.version})
            values: dict[str, object] = {
                name: getattr(change, name)
                for name in ("title", "doc_type", "audience", "publisher", "language")
                if name in change.fields and getattr(change, name) != getattr(before, name)
            }
            equipment = before.equipment
            if change.equipment is not None and "equipment" in change.fields:
                equipment = each_once(change.equipment)
            if not values and equipment == before.equipment:
                return before
            uow.knowledge.change_document(document_id, values, equipment)
            models = [one.model for one in equipment]
            if {"title", "doc_type"} & set(values) or models != [
                one.model for one in before.equipment
            ]:
                self._prepare_again(uow, before)
            uow.audit.record(
                action="knowledge.document_changed",
                resource_type=DOCUMENT,
                resource_id=document_id,
                changes={
                    **{
                        name: {"old": getattr(before, name), "new": value}
                        for name, value in values.items()
                    },
                    **(
                        {}
                        if equipment == before.equipment
                        else {"equipment": {"old": len(before.equipment), "new": len(equipment)}}
                    ),
                },
            )
            found = uow.knowledge.get(document_id)
            uow.commit()
            return found

    @staticmethod
    def _prepare_again(uow: UnitOfWork, document: DocumentRecord) -> None:
        for version in document.versions:
            if version.status is VersionStatus.QUARANTINED:
                # Its check goes on, and the preparation after it reads the new details.
                continue
            cancelled = uow.knowledge.cancel_open_job(version.id)
            if cancelled is JobKind.PREPARE or version.index_job_id is not None:
                add_job(uow, version.id, JobKind.PREPARE)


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


@dataclass(frozen=True, slots=True, kw_only=True)
class VersionPage:
    """A page as the assistants will read it, and where a person should look."""

    page_count: int
    # None: a worker has not come to it yet.
    page: ReadPage | None
    problems: Mapping[PageProblem, tuple[int, ...]]


class GetVersionPage(_KnowledgeUseCase):
    def execute(
        self, actor: ActorContext, document_id: UUID, version_id: UUID, number: int
    ) -> VersionPage:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            version = _version_of(uow.knowledge.get(document_id), version_id)
            # A file that is not checked, was refused, or was deleted has no text to show.
            if (
                version.page_count is None
                or version.file_deleted_at is not None
                or not 1 <= number <= version.page_count
            ):
                raise NotFoundError()
            return VersionPage(
                page_count=version.page_count,
                page=uow.knowledge.page(version_id, number),
                problems=uow.knowledge.problem_pages(version_id),
            )


class GetOperation(_KnowledgeUseCase):
    """So far only the checks and preparations of documents are operations."""

    def execute(self, actor: ActorContext, operation_id: UUID) -> JobRecord:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.knowledge.job(operation_id)
