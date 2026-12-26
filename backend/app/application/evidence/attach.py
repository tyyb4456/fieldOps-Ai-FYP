"""A form uses the drafts that its sender uploaded for it (ADR 0008, decision 18).

It runs in the transaction of the form, so the files are used exactly when the note, answer,
reopening, or report is saved, and never twice.
"""

from collections.abc import Sequence
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.common.exceptions import InvalidInputError
from app.domain.evidence.enums import SHOWN, EvidenceStatus, FileUse
from app.domain.evidence.rules import FILES_PER_COMPLAINT
from app.domain.organizations.enums import Role

_FIELD = {"field": "evidence_ids"}


def unique_ids(evidence_ids: Sequence[UUID]) -> list[UUID]:
    """In the order sent, each once. Checked before any transaction."""
    unique = list(dict.fromkeys(evidence_ids))
    if len(unique) > FILES_PER_COMPLAINT:
        raise InvalidInputError(
            f"Add at most {FILES_PER_COMPLAINT} photos and files.", details=_FIELD
        )
    return unique


def use_files(
    uow: UnitOfWork,
    actor: ActorContext,
    evidence_ids: Sequence[UUID],
    *,
    complaint_id: UUID,
    role: Role,
    used_for: FileUse,
    used_by_id: UUID,
    work_order_id: UUID | None = None,
) -> list[str]:
    """Only drafts of this person, of this complaint, from the same side, and, for a
    technician, of this job. Returns the IDs to save with the form."""
    if not evidence_ids:
        return []
    found = {record.id: record for record in uow.evidence.lock_many(evidence_ids)}
    for evidence_id in evidence_ids:
        record = found.get(evidence_id)
        if (
            record is None
            or record.submitted_by_user_id != actor.user_id
            or record.complaint_id != complaint_id
            or record.submitted_role is not role
            or (work_order_id is not None and record.work_order_id != work_order_id)
        ):
            # The same answer for a file of somebody else and one that does not exist.
            raise InvalidInputError(
                "A file was not found. Remove it and add it again.", details=_FIELD
            )
        if record.status is EvidenceStatus.PENDING:
            raise InvalidInputError(
                "A file is still being uploaded. Wait a moment.", details=_FIELD
            )
        if record.status is EvidenceStatus.REFUSED:
            raise InvalidInputError(
                "A file did not pass the virus check. Remove it, and send the form without it.",
                details=_FIELD,
            )
        # One that is still being checked is fine: the words of a person do not wait for it.
        if record.status not in SHOWN or record.used_for is not None:
            raise InvalidInputError(
                "A file was already sent, or is no longer there. Remove it and add it again.",
                details=_FIELD,
            )
    uow.evidence.use(evidence_ids, used_for, used_by_id)
    return [str(evidence_id) for evidence_id in evidence_ids]
