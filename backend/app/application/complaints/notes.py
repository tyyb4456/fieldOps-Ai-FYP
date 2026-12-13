"""More details from a customer for a complaint that is not finished (Doc 03 §4.18)."""

from collections.abc import Sequence
from typing import ClassVar
from uuid import UUID

from app.application.complaints.closing import lock_own_complaint
from app.application.complaints.ports import NoteRecord
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import ComplaintStateError, InvalidInputError
from app.domain.complaints.rules import check_note
from app.domain.lifecycle import FINISHED
from app.domain.organizations.enums import Role


class AddComplaintNote:
    """Notes are never changed later. They need no version: they overwrite nothing."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_UPDATE_OWN
    _operation = "complaint.add_note"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        body: str,
        *,
        evidence_ids: Sequence[UUID] = (),
        idempotency_key: str,
    ) -> NoteRecord:
        actor.require(self.required_permission)
        if evidence_ids:
            raise InvalidInputError("Files cannot be added yet.", details={"field": "evidence_ids"})
        body = check_note(body)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"complaint_id": complaint_id, "body": body},
            )
            if stored is not None and stored.resource_id is not None:
                uow.lifecycle.get(complaint_id)  # Only for someone who may still see it.
                return uow.lifecycle.note(stored.resource_id)
            complaint = lock_own_complaint(uow, actor, complaint_id)
            if complaint.status in FINISHED:
                raise ComplaintStateError(details={"current_status": complaint.status})
            note = uow.lifecycle.add_note(complaint_id, body, author_role=Role.CUSTOMER)
            uow.audit.record(
                action="complaint.note_added",
                resource_type="complaint",
                resource_id=complaint_id,
                # Not the text: it may be about people (Doc 03 §12).
                changes={"note_id": note.id},
            )
            uow.idempotency.complete(
                operation=self._operation, key=idempotency_key, resource_id=note.id, result={}
            )
            uow.commit()
            return note
