"""Uploading one photo or file in one request (ADR 0008, decisions 15 and 16).

The row is saved before the file, as ``pending``. Once the file is stored it becomes
``available``, or ``checking`` when it needs a virus scan first (``checking.py``). So there is
never a stored file without a row, and the cleanup finds whatever did not finish
(``cleanup.py``). Sending the same request again finishes an upload that broke off.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import ClassVar
from uuid import UUID, uuid4

from app.application.complaints.closing import lock_own_complaint
from app.application.context import ActorContext
from app.application.evidence.checking import EVIDENCE, ask_for_check
from app.application.evidence.content import CleanFile, clean_file
from app.application.evidence.ports import EvidenceRecord, NewEvidence
from app.application.files import FileStorage
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.work_orders.technician import lock_own_work
from app.common.exceptions import (
    ComplaintStateError,
    FileLimitReachedError,
    RateLimitedError,
    UploadExpiredError,
    WorkOrderStateError,
)
from app.domain.complaints.rules import reopen_deadline
from app.domain.evidence.enums import EvidenceStatus, EvidenceType, FileUse
from app.domain.evidence.rules import (
    FILES_PER_COMPLAINT,
    FILES_PER_HOUR,
    check_description,
    customer_may_add_files,
    shown_name,
)
from app.domain.organizations.enums import Role
from app.domain.work_orders.rules import WORK_UNDER_WAY

_HOUR = timedelta(hours=1)


def preview_key(storage_key: str) -> str:
    """Next to the file, with the same ID."""
    return f"{storage_key.rsplit('.', 1)[0]}-preview.jpg"


@dataclass(frozen=True, slots=True, kw_only=True)
class FileUpload:
    # As the browser says. The content decides what it is.
    name: str
    content: bytes
    description: str | None = None
    # For a form that is sent later: a note, an answer, a reopening, or a report.
    draft: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class _Place:
    """Where a new file goes, after the checks."""

    complaint_id: UUID
    work_order_id: UUID | None
    role: Role
    used_for: FileUse | None
    used_by_id: UUID | None


class _Upload:
    _operation: ClassVar[str]

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        storage: FileStorage,
        *,
        per_hour: int = FILES_PER_HOUR,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage
        self._per_hour = per_hour

    def _upload(
        self,
        actor: ActorContext,
        target_id: UUID,
        file: FileUpload,
        place: Callable[[UnitOfWork], _Place],
        *,
        idempotency_key: str,
    ) -> EvidenceRecord:
        # Before the transaction: reading a photo takes a while, and needs no database.
        clean = clean_file(file.content)
        name = shown_name(file.name)
        description = check_description(file.description)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "target_id": target_id,
                    "sha256": sha256(file.content).hexdigest(),
                    "name": name,
                    "description": description,
                    "draft": file.draft,
                },
            )
            if stored is not None and stored.resource_id is not None:
                record = uow.evidence.get(stored.resource_id)
            else:
                record = self._add(uow, actor, place(uow), clean, name, description)
                uow.idempotency.complete(
                    operation=self._operation,
                    key=idempotency_key,
                    resource_id=record.id,
                    result={},
                )
                uow.commit()
        if record.status is EvidenceStatus.REJECTED:
            # The first attempt broke off, and was cleaned up since. Rare: after an hour.
            raise UploadExpiredError()
        if record.status is EvidenceStatus.PENDING:
            record = self._store(actor, record, clean)
        return record

    def _add(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        place: _Place,
        clean: CleanFile,
        name: str,
        description: str | None,
    ) -> EvidenceRecord:
        if actor.user_id is None:
            raise RuntimeError("only a person uploads a file")
        since = datetime.now(UTC) - _HOUR
        if uow.evidence.count_since(actor.user_id, since) >= self._per_hour:
            raise RateLimitedError(
                "Too many files in one hour. Try again later.", details={"remaining": 0}
            )
        if uow.evidence.count_for_complaint(place.complaint_id) >= FILES_PER_COMPLAINT:
            raise FileLimitReachedError(
                f"A complaint can have at most {FILES_PER_COMPLAINT} photos and files.",
                details={"limit": FILES_PER_COMPLAINT},
            )
        evidence_id = uuid4()
        record = uow.evidence.add(
            NewEvidence(
                id=evidence_id,
                complaint_id=place.complaint_id,
                work_order_id=place.work_order_id,
                submitted_role=place.role,
                evidence_type=clean.kind.evidence_type,
                content_type=clean.kind.content_type,
                size_bytes=len(clean.content),
                checksum_sha256=sha256(clean.content).hexdigest(),
                original_file_name=name,
                description=description,
                storage_key=(
                    f"{EVIDENCE}/{actor.organization_id}/{evidence_id}.{clean.kind.extension}"
                ),
                used_for=place.used_for,
                used_by_id=place.used_by_id,
            )
        )
        uow.audit.record(
            action="evidence.uploaded",
            resource_type=EVIDENCE,
            resource_id=record.id,
            # Not the name: it may be about people.
            changes={
                "complaint_id": place.complaint_id,
                "work_order_id": place.work_order_id,
                "type": record.evidence_type,
                "used_for": place.used_for,
                "sha256": record.checksum_sha256,
            },
        )
        return record

    def _store(
        self, actor: ActorContext, record: EvidenceRecord, clean: CleanFile
    ) -> EvidenceRecord:
        """Outside any transaction, because a storage can be slow. If this breaks off, the row
        stays pending, and the same request finishes it, or the cleanup deletes it."""
        self._storage.save(record.storage_key, clean.content)
        if clean.preview is not None:
            self._storage.save(preview_key(record.storage_key), clean.preview)
        with self._open_unit_of_work(actor) as uow:
            current = uow.evidence.get(record.id, lock=True)
            if current.status is not EvidenceStatus.PENDING:
                # Finished by a repeated request, or discarded by the cleanup meanwhile.
                if current.status is EvidenceStatus.REJECTED:
                    raise UploadExpiredError()
                return current
            # A photo was written anew by the server. Anything else is what a stranger sent.
            is_photo = record.evidence_type is EvidenceType.PHOTO
            finished = uow.evidence.finish(
                record.id, EvidenceStatus.AVAILABLE if is_photo else EvidenceStatus.CHECKING
            )
            if not is_photo:
                ask_for_check(uow, record.id)
            uow.commit()
            return finished


class UploadComplaintFile(_Upload):
    """A customer adds a photo or file to a complaint of their account: at once, or as a draft
    for a form. After the end of a complaint, only as a draft for a reopening."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_UPDATE_OWN
    _operation = "evidence.upload_to_complaint"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        file: FileUpload,
        *,
        idempotency_key: str,
    ) -> EvidenceRecord:
        actor.require(self.required_permission)

        def place(uow: UnitOfWork) -> _Place:
            complaint = lock_own_complaint(uow, actor, complaint_id)
            reopen_until = reopen_deadline(
                complaint.status,
                complaint.completed_at,
                complaint.closed_by,
                window_days=uow.lifecycle.settings().reopen_window_days,
            )
            if not customer_may_add_files(
                complaint.status, reopen_until, now=datetime.now(UTC), draft=file.draft
            ):
                raise ComplaintStateError(details={"current_status": complaint.status})
            return _Place(
                complaint_id=complaint.id,
                work_order_id=None,
                role=Role.CUSTOMER,
                used_for=None if file.draft else FileUse.COMPLAINT,
                used_by_id=None if file.draft else complaint.id,
            )

        return self._upload(actor, complaint_id, file, place, idempotency_key=idempotency_key)


class UploadJobFile(_Upload):
    """The technician who is responsible for a job now adds a photo or file to it, while the
    work is under way: at once, or as a draft for the report or an answer."""

    required_permission: ClassVar[Permission] = Permission.EVIDENCE_UPLOAD_ASSIGNED
    _operation = "evidence.upload_to_job"

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        file: FileUpload,
        *,
        idempotency_key: str,
    ) -> EvidenceRecord:
        actor.require(self.required_permission)

        def place(uow: UnitOfWork) -> _Place:
            work = lock_own_work(uow, actor, work_order_id)
            if work.work_order.status not in WORK_UNDER_WAY:
                raise WorkOrderStateError(details={"current_status": work.work_order.status})
            return _Place(
                complaint_id=work.complaint.id,
                work_order_id=work.work_order.id,
                role=Role.TECHNICIAN,
                used_for=None if file.draft else FileUse.JOB,
                used_by_id=None if file.draft else work.work_order.id,
            )

        return self._upload(actor, work_order_id, file, place, idempotency_key=idempotency_key)
