"""What an admin corrects on an open complaint."""

from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import ComplaintStateError, InvalidInputError, StaleVersionError
from app.domain.complaints.enums import Priority, Severity
from app.domain.lifecycle import FINISHED


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintCorrection:
    """None leaves a value as it is."""

    expected_version: int
    priority: Priority | None = None
    severity: Severity | None = None
    asset_id: UUID | None = None


class UpdateComplaint:
    """Changing one value never changes another: severity does not set the priority."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_UPDATE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, complaint_id: UUID, correction: ComplaintCorrection
    ) -> ComplaintRecord:
        """From the page of the complaint."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            updated = self.change_in(uow, actor, complaint_id, correction)
            uow.commit()
            return updated

    def change_in(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        complaint_id: UUID,
        correction: ComplaintCorrection,
    ) -> ComplaintRecord:
        """In the caller's transaction, which commits. The click on a card calls this
        (ADR 0012)."""
        actor.require(self.required_permission)
        complaint = uow.lifecycle.get(complaint_id, lock=True)
        if complaint.version != correction.expected_version:
            raise StaleVersionError(details={"current_version": complaint.version})
        changes = find_changes(uow, complaint, correction)
        if not changes:
            return complaint
        updated = uow.lifecycle.update(
            complaint.id, {field: change["new"] for field, change in changes.items()}
        )
        uow.audit.record(
            action="complaint.updated",
            resource_type="complaint",
            resource_id=complaint.id,
            changes=changes,
        )
        return updated


def find_changes(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    correction: ComplaintCorrection,
    *,
    lock_asset: bool = True,
) -> dict[str, dict[str, object]]:
    """The old and the new value of each field that would change. Raises when that is not
    allowed. The version is checked by the use case. ``lock_asset``: not for who only looks."""
    if complaint.status in FINISHED:
        raise ComplaintStateError(details={"current_status": complaint.status})
    changes: dict[str, dict[str, object]] = {
        field: {"old": getattr(complaint, field), "new": value}
        for field, value in (
            ("priority", correction.priority),
            ("severity", correction.severity),
            ("asset_id", correction.asset_id),
        )
        if value is not None and getattr(complaint, field) != value
    }
    if "asset_id" in changes and correction.asset_id is not None:
        _check_asset(uow, complaint, correction.asset_id, lock=lock_asset)
    return changes


def _check_asset(
    uow: UnitOfWork, complaint: ComplaintRecord, asset_id: UUID, *, lock: bool
) -> None:
    if uow.lifecycle.has_work_order(complaint.id):
        # The technician was chosen for the skills that this asset needs.
        raise ComplaintStateError(
            "The asset cannot change after a work order exists.",
            details={"current_status": complaint.status},
        )
    asset = uow.lifecycle.find_asset(asset_id, lock=lock)
    if (
        asset is None
        or not asset.active
        or asset.customer_account_id != complaint.customer_account_id
    ):
        raise InvalidInputError(
            "Choose an active asset of the same customer account.",
            details={"field": "asset_id"},
        )
