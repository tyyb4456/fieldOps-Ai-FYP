"""The assistant prepares the report of a new problem (ADR 0010, decisions 4 and 5).

Everything that is written in it are exact parts of what the customer has said in this chat. And
a similar complaint comes first: without naming it there is no card, and with it the card asks the
customer whether this is really another problem.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.complaints.create import SimilarComplaint, lock_for_report
from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.conversations.actions import Place, Prepared, check_place, put_card
from app.application.conversations.ports import MessageRecord
from app.application.conversations.quoted_notes import (
    Quote,
    find_quote,
    join_quotes,
    written_messages,
)
from app.application.conversations.reports import (
    DETAILS,
    account_of,
    new_complaint,
    report_content,
    similar_to,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import InvalidInputError, MissingFieldsError
from app.domain.complaints.enums import Severity
from app.domain.complaints.rules import check_description, check_symptoms, reopen_deadline
from app.domain.conversations.actions import OPEN_FOR, ActionEffect, ActionKind


@dataclass(frozen=True, slots=True, kw_only=True)
class WantedReport:
    """What a model proposes. All of it is checked."""

    description: Sequence[str]
    asset_id: UUID | None = None
    is_not_listed: bool = False
    # By the names in ``DETAILS``.
    details: dict[str, str] = field(default_factory=dict)
    severity: Severity | None = None
    follow_up_of_complaint_id: UUID | None = None
    # References of similar complaints that the customer was asked about.
    different_from: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True, kw_only=True)
class SimilarFirst:
    """There is no card. The customer must be asked about these first."""

    similar: Sequence[SimilarComplaint]


def _quote(text: str, written: Sequence[MessageRecord], field_name: str) -> Quote:
    found = find_quote(text, written)
    if found is None:
        raise InvalidInputError(
            f"No card was made. {field_name} must be copied exactly from a message that the"
            " customer wrote in this chat, without a change and without a translation.",
            details={"field": field_name},
        )
    return found


def _equipment(wanted: WantedReport, of_the_chat: UUID | None) -> UUID | None:
    if wanted.asset_id is not None and wanted.is_not_listed:
        raise InvalidInputError("Give the asset_id, or say that it is not listed. Not both.")
    if wanted.is_not_listed:
        return None
    asset_id = wanted.asset_id or of_the_chat
    if asset_id is None:
        raise MissingFieldsError(
            "It must be clear which equipment it is. get_customer_assets has the asset_id. If it is"
            " not clear, ask the customer.",
            details={"missing_fields": ["asset_id"]},
        )
    return asset_id


def _check_follow_up(uow: UnitOfWork, complaint_id: UUID) -> None:
    """Only when it is too late to open it again, as in the app."""
    earlier = uow.lifecycle.get(complaint_id)
    until = reopen_deadline(
        earlier.status,
        earlier.completed_at,
        earlier.closed_by,
        window_days=uow.lifecycle.settings().reopen_window_days,
    )
    if until is not None and datetime.now(UTC) <= until:
        raise InvalidInputError(
            f"{earlier.reference} can still be opened again. Use reopen_complaint if it is the same"
            " problem, and no follow_up_of if it is another one."
        )


class PrepareReport:
    """Creates no complaint. Only the click on the card does."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CREATE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, place: Place, answered_message_id: UUID, wanted: WantedReport
    ) -> Prepared | SimilarFirst:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(place.conversation_id)
            check_place(conversation, None)
            written = written_messages(uow, conversation.id, answered_message_id)
            description = join_quotes(
                [_quote(text, written, "description") for text in wanted.description]
            )
            details = {
                name: _quote(wanted.details[name], written, name).text
                for name in DETAILS
                if name in wanted.details
            }
            check_symptoms(details)
            new = NewAction(
                conversation_id=conversation.id,
                run_id=place.run_id,
                kind=ActionKind.CREATE_COMPLAINT,
                complaint_id=None,
                asset_id=_equipment(wanted, conversation.asset_id),
                follow_up_of_complaint_id=wanted.follow_up_of_complaint_id,
                content=report_content(
                    description=check_description(description),
                    details=details,
                    severity=wanted.severity,
                ),
                expires_at=datetime.now(UTC) + OPEN_FOR,
            )
            if new.follow_up_of_complaint_id is not None:
                _check_follow_up(uow, new.follow_up_of_complaint_id)
            account_id = account_of(uow, actor, new)
            if account_id is not None:
                # Before the conversation, as the click does it. The new row points to the
                # equipment, so in another order the two could wait for each other.
                lock_for_report(uow, actor, new_complaint(new, account_id))
            similar = similar_to(uow, actor, new)
            if any(one.reference not in wanted.different_from for one in similar):
                return SimilarFirst(similar=similar)
            return put_card(
                uow,
                place,
                new,
                ActionEffect.CREATED,
                reference=None,
                asks_if_different=bool(similar),
                asks_for_whom=account_id is None,
            )
