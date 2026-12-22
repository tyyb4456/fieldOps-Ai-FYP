"""An admin releases a technician or changes a complaint, on a card in their chat (ADR 0012).

The assistant only prepares it. The click runs the use case of the screen (``ReleaseAssignment``,
``UpdateComplaint``) in the transaction of the card, with the same permission, state and version
checks, the same audit and the same outbox event.

Both cards remember what the admin saw: who has the job, or the values before the change. When
that is not true any more, the card has ended. So a click never releases a later technician, and
never overwrites a value that somebody else has set since.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from app.application.complaints.ports import AssetSummary, ComplaintRecord
from app.application.complaints.update import (
    ComplaintCorrection,
    UpdateComplaint,
    find_changes,
)
from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.ports import UnitOfWork
from app.application.work_orders.ports import AssignmentRecord, WorkOrderRecord
from app.application.work_orders.release import ReleaseAssignment
from app.common.exceptions import ComplaintStateError, InvalidInputError, WorkOrderStateError
from app.domain.complaints.enums import Priority, Severity
from app.domain.conversations.actions import ActionEffect
from app.domain.work_orders.enums import AssignmentStatus, CompletionOutcome, WorkOrderStatus
from app.domain.work_orders.rules import WorkOrderAction, admin_actions


def _no_new_unit_of_work(_: ActorContext) -> UnitOfWork:
    raise RuntimeError("a card runs in its own transaction")


# --- Releasing a technician ---------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class JobOnCard:
    """As it is now."""

    id: UUID
    reference: str
    status: WorkOrderStatus
    # The click sends it back, as the page of the job does.
    version: int


def _job(uow: UnitOfWork, assignment_id: UUID | None) -> tuple[AssignmentRecord, WorkOrderRecord]:
    if assignment_id is None:
        raise RuntimeError("a release always has its assignment")
    assignment = uow.work.assignment(assignment_id)
    return assignment, uow.work.get(assignment.work_order_id)


def job_on_card(uow: UnitOfWork, assignment_id: UUID | None) -> tuple[AssignmentRecord, JobOnCard]:
    assignment, order = _job(uow, assignment_id)
    return assignment, JobOnCard(
        id=order.id, reference=order.reference, status=order.status, version=order.version
    )


def release_effect(
    uow: UnitOfWork, actor: ActorContext, action: NewAction, complaint: ComplaintRecord
) -> ActionEffect:
    """What a click does now. Raises when it is not possible, as the use case would."""
    actor.require(ReleaseAssignment.required_permission)
    assignment, order = _job(uow, action.assignment_id)
    if order.complaint_id != complaint.id:
        raise RuntimeError("a release is always about the job of its complaint")
    now = uow.work.open_assignment(order.id)
    reports = uow.work.submissions(order.id)
    not_fixed = bool(reports) and reports[-1].content.outcome is CompletionOutcome.NOT_FIXED
    if (
        now is None
        or now.id != assignment.id
        or WorkOrderAction.RELEASE not in admin_actions(order.status, not_fixed=not_fixed)
    ):
        raise WorkOrderStateError(details={"current_status": order.status})
    return ActionEffect.RELEASED


def is_released(uow: UnitOfWork, assignment_id: UUID | None) -> bool:
    """On the page of the job, or in another chat."""
    assignment, order = _job(uow, assignment_id)
    # The end of the whole job cancels its assignment too.
    return (
        assignment.status is AssignmentStatus.CANCELLED
        and order.status is not WorkOrderStatus.CANCELLED
    )


def release_from_card(
    uow: UnitOfWork,
    actor: ActorContext,
    action: NewAction,
    complaint: ComplaintRecord,
    expected_version: int,
) -> ActionEffect:
    # The use case releases whoever has the job. The card is about one technician.
    effect = release_effect(uow, actor, action, complaint)
    assignment, _ = _job(uow, action.assignment_id)
    ReleaseAssignment(_no_new_unit_of_work).release_in(
        uow,
        actor,
        assignment.work_order_id,
        reason=str(action.content["reason"]),
        expected_version=expected_version,
    )
    return effect


# --- Changing a complaint -----------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class ChangeOnCard:
    """``priority`` and ``severity`` with their codes, ``asset`` with the names of the equipment."""

    field: str
    # None: there was no value.
    old: str | None
    new: str


type _Changes = Mapping[str, Mapping[str, str | None]]


def saved_changes(changes: Mapping[str, Mapping[str, object]]) -> dict[str, object]:
    """For the content of the card: the values as text."""
    return {
        "changes": {
            field: {
                side: None if change[side] is None else str(change[side]) for side in ("old", "new")
            }
            for field, change in changes.items()
        }
    }


def _changes(content: Mapping[str, object]) -> _Changes:
    return cast("_Changes", content["changes"])


def _correction(content: Mapping[str, object], expected_version: int) -> ComplaintCorrection:
    """Only the fields that the card names. The others stay as they are."""
    new = {field: change["new"] for field, change in _changes(content).items()}
    priority, severity, asset = new.get("priority"), new.get("severity"), new.get("asset_id")
    return ComplaintCorrection(
        expected_version=expected_version,
        priority=None if priority is None else Priority(priority),
        severity=None if severity is None else Severity(severity),
        asset_id=None if asset is None else UUID(asset),
    )


def change_effect(
    uow: UnitOfWork, actor: ActorContext, action: NewAction, complaint: ComplaintRecord
) -> ActionEffect:
    """What a click does now. Raises when it is not possible, as the use case would, and when a
    value is not the one that the card shows as the old one."""
    actor.require(UpdateComplaint.required_permission)
    try:
        found = find_changes(
            uow, complaint, _correction(action.content, complaint.version), lock_asset=False
        )
    except InvalidInputError as error:
        # The equipment was switched off, or belongs to another customer now.
        raise ComplaintStateError(error.message) from error
    if saved_changes(found)["changes"] != _changes(action.content):
        raise ComplaintStateError(
            "Somebody has changed this in the meantime.",
            details={"current_status": complaint.status},
        )
    return ActionEffect.CHANGED


def equipment_name(asset: AssetSummary) -> str:
    """What tells two of the same type apart, without the address of the site."""
    parts = (
        asset.type_name,
        " ".join(filter(None, (asset.manufacturer, asset.model))),
        asset.reference,
        asset.location,
    )
    return " · ".join(filter(None, parts))


def changes_on_card(uow: UnitOfWork, content: Mapping[str, object]) -> Sequence[ChangeOnCard]:
    def equipment(asset_id: str | None) -> str | None:
        return (
            None
            if asset_id is None
            else equipment_name(uow.lifecycle.asset_summary(UUID(asset_id)))
        )

    shown = []
    for field in ("priority", "severity", "asset_id"):
        change = _changes(content).get(field)
        if change is None:
            continue
        old, new = change["old"], change["new"]
        if field == "asset_id":
            field, old, new = "asset", equipment(old), equipment(new)
        shown.append(ChangeOnCard(field=field, old=old, new=new or ""))
    return shown


def change_from_card(
    uow: UnitOfWork,
    actor: ActorContext,
    action: NewAction,
    complaint: ComplaintRecord,
    expected_version: int,
) -> ActionEffect:
    effect = change_effect(uow, actor, action, complaint)
    UpdateComplaint(_no_new_unit_of_work).change_in(
        uow, actor, complaint.id, _correction(action.content, expected_version)
    )
    return effect
