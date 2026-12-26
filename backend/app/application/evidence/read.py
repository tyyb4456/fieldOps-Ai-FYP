"""Who sees which photos and files, and their content (ADR 0008, decision 17).

Files are only ever given out here, after these checks. There is no public link.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.evidence.content import PREVIEW_TYPE
from app.application.evidence.ports import EvidenceRecord
from app.application.evidence.upload import preview_key
from app.application.files import FileMissingError, FileStorage
from app.application.permissions import READ_COMPLAINTS, Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import FileNotReadyError, NotFoundError
from app.domain.evidence.enums import EvidenceStatus, EvidenceType
from app.domain.evidence.rules import JPEG, PDF, PNG, WEBP, download_name


class ListComplaintFiles:
    """The used files of a complaint that the reader may see, the oldest first."""

    required_permission: ClassVar[frozenset[Permission]] = READ_COMPLAINTS

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, complaint_id: UUID) -> Sequence[EvidenceRecord]:
        actor.require_any(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            uow.lifecycle.get(complaint_id)  # Only for somebody who may see the complaint.
            return uow.evidence.for_complaint(complaint_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class FileContent:
    content: bytes
    content_type: str
    # Safe for a header and a file system, with the ending of what the file really is.
    file_name: str


_KINDS = {kind.content_type: kind for kind in (JPEG, PNG, WEBP, PDF)}


class GetFileContent:
    """The file itself, or the small preview of a photo."""

    required_permission: ClassVar[frozenset[Permission]] = READ_COMPLAINTS

    def __init__(self, open_unit_of_work: UnitOfWorkFactory, storage: FileStorage) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage

    def execute(self, actor: ActorContext, evidence_id: UUID, *, preview: bool) -> FileContent:
        actor.require_any(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            record = uow.evidence.visible(evidence_id)
        if record.status is EvidenceStatus.REFUSED:
            raise FileNotReadyError("This file did not pass the virus check, and was deleted.")
        if record.status is not EvidenceStatus.AVAILABLE:
            raise FileNotReadyError()
        kind = _KINDS[record.content_type]
        if preview and record.evidence_type is not EvidenceType.PHOTO:
            raise NotFoundError("Only photos have a preview.")
        key = preview_key(record.storage_key) if preview else record.storage_key
        try:
            content = self._storage.read(key)
        except FileMissingError:
            raise NotFoundError() from None
        name = download_name(record.original_file_name, kind)
        if preview:
            name = f"{name.rsplit('.', 1)[0]}-preview.jpg"
        return FileContent(
            content=content,
            content_type=PREVIEW_TYPE if preview else record.content_type,
            file_name=name,
        )
