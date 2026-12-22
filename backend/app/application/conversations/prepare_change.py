"""The assistant prepares the release of a technician, or a change of a complaint (ADR 0012).

Nothing changes here: no status, no audit, no outbox event. A card waits in the chat, and only the
admin's click does it, with the use case of the screen. Reassigning is two steps: the release, and
then the normal assignment review that follows from it.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.complaints.update import ComplaintCorrection, find_changes
from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.conversations.actions import Place, Prepared, put_card
from app.application.conversations.change_cards import (
    ChangeOnCard,
    change_effect,
    changes_on_card,
    release_effect,
    saved_changes,
)
from app.application.conversations.prepare_decision import check_admin_place
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.reviews.decisions import clean_comment
from app.common.exceptions import InvalidInputError
from app.domain.complaints.enums import Priority, Severity
from app.domain.conversations.actions import OPEN_FOR, ActionKind


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedRelease:
    prepared: Prepared
    technician_name: str
    job_reference: str
    reason: str


class PrepareRelease:
    """Only in an admin's chat. In a chat about one complaint, only for this complaint."""

    required_permission: ClassVar[Permission] = Permission.ASSIGNMENT_REJECT

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, place: Place, complaint_id: UUID, *, reason: str
    ) -> PreparedRelease:
        actor.require(self.required_permission)
        reason = clean_comment(reason, required=True) or ""
        with self._open_unit_of_work(actor) as uow:
            check_admin_place(uow, place, complaint_id)
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            order = uow.work.open_for(complaint.id)
            assignment = None if order is None else uow.work.open_assignment(order.id)
            if order is None or assignment is None:
                raise InvalidInputError(
                    "No technician has a job for this complaint now, so nobody can be released."
                )
            new = NewAction(
                conversation_id=place.conversation_id,
                run_id=place.run_id,
                kind=ActionKind.RELEASE_ASSIGNMENT,
                complaint_id=complaint.id,
                assignment_id=assignment.id,
                content={"reason": reason},
                expires_at=datetime.now(UTC) + OPEN_FOR,
            )
            effect = release_effect(uow, actor, new, complaint)
            prepared = put_card(uow, place, new, effect, reference=complaint.reference)
            return PreparedRelease(
                prepared=prepared,
                technician_name=assignment.technician_name,
                job_reference=order.reference,
                reason=reason,
            )


@dataclass(frozen=True, slots=True, kw_only=True)
class WantedChange:
    """None leaves a value as it is."""

    priority: Priority | None = None
    severity: Severity | None = None
    asset_id: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedChange:
    prepared: Prepared
    changes: tuple[ChangeOnCard, ...]


class PrepareComplaintChange:
    """Only in an admin's chat. In a chat about one complaint, only for this complaint."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_UPDATE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, place: Place, complaint_id: UUID, wanted: WantedChange
    ) -> PreparedChange:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            check_admin_place(uow, place, complaint_id)
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            changes = find_changes(
                uow,
                complaint,
                ComplaintCorrection(
                    expected_version=complaint.version,
                    priority=wanted.priority,
                    severity=wanted.severity,
                    asset_id=wanted.asset_id,
                ),
                lock_asset=False,
            )
            if not changes:
                raise InvalidInputError(
                    "Nothing would change: give a priority, a severity or an asset_id that the"
                    " complaint does not have yet."
                )
            new = NewAction(
                conversation_id=place.conversation_id,
                run_id=place.run_id,
                kind=ActionKind.CHANGE_COMPLAINT,
                complaint_id=complaint.id,
                asset_id=wanted.asset_id if "asset_id" in changes else None,
                content=saved_changes(changes),
                expires_at=datetime.now(UTC) + OPEN_FOR,
            )
            effect = change_effect(uow, actor, new, complaint)
            shown = tuple(changes_on_card(uow, new.content))
            prepared = put_card(uow, place, new, effect, reference=complaint.reference)
            return PreparedChange(prepared=prepared, changes=shown)
