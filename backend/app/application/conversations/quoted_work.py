"""What a technician has written in a chat, saved word for word on their job (ADR 0013).

It is saved without a card, so the exact quotation is its protection: a model cannot add,
translate, round or make up anything, and an order hidden in another text cannot be saved. The
job is checked here too: a chat about a job writes only to this one.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.ports import ConversationRecord
from app.application.conversations.quoted_notes import (
    Quote,
    find_quote,
    plain,
    written_messages,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.work_orders.ports import NewWorkUpdate, WorkOrderRecord, WorkUpdateRecord
from app.application.work_orders.technician import AddWorkUpdate
from app.common.exceptions import (
    IdempotencyKeyReusedError,
    InvalidInputError,
    NotFoundError,
    WorkOrderStateError,
)
from app.domain.work_orders.enums import WorkOrderStatus, WorkUpdateType
from app.domain.work_orders.measurements import Measured, find_measurement
from app.domain.work_orders.rules import WORK_UNDER_WAY

# "wo 2" with a space and small letters is not a job: in Roman Urdu it means "those 2".
_JOB = re.compile(r"\b(?:WO[\s-]*|[Ww][Oo]-?)0*(\d+)\b")
_NOT_THEIR_WORDS = (
    "Nothing was saved. The text must be copied exactly from a message that the technician wrote"
    " in this chat, without a change and without a translation."
)
_NOT_MEASURED = (
    "Nothing was saved. The text must have the number directly before its unit, both as the"
    " technician wrote them, such as 2.5 bar. If they gave no number or no unit, ask for it."
)


@dataclass(frozen=True, slots=True, kw_only=True)
class WantedWork:
    """What the model points to."""

    # Not a measurement: each text becomes an entry of its own.
    texts: Sequence[str]
    update_type: WorkUpdateType
    # Only for a measurement.
    value: str | None = None
    unit: str | None = None
    # The reference of the job, or None.
    job: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class QuotedWork:
    # As the technician wrote it.
    text: str
    value: Decimal | None
    unit: str | None
    # It was saved before, so there is no second entry.
    was_there: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedWork:
    work_order_id: UUID
    job: str
    entries: Sequence[QuotedWork]


def job_to_write_to(
    uow: UnitOfWork, conversation: ConversationRecord, reference: str | None
) -> WorkOrderRecord:
    if conversation.work_order_id is not None:
        own = uow.work.get(conversation.work_order_id)
        if reference not in (None, own.reference):
            raise InvalidInputError(
                f"Nothing was saved. This chat is about {own.reference}, and only this job can be"
                " changed here. For another one, the technician uses its page or its chat."
            )
        return own
    if reference is not None:
        found = uow.work.assigned_page(statuses=None, reference=reference, after_id=None, limit=1)
        if not found:
            raise NotFoundError()
        return found[0]
    under_way = uow.work.assigned_page(statuses=WORK_UNDER_WAY, after_id=None, limit=2)
    if len(under_way) == 1:
        return under_way[0]
    raise InvalidInputError(
        "Nothing was saved. "
        + (
            "More than one job is under way. Ask the technician which one it is, and give its"
            " reference."
            if under_way
            else "No job is under way. If they mean one that has not started, ask which one, and"
            " give its reference. A job is started on its page."
        )
    )


def check_under_way(job: WorkOrderRecord) -> None:
    if job.status in WORK_UNDER_WAY:
        return
    raise WorkOrderStateError(
        f"Nothing was saved. The work on {job.reference} has not started. The technician starts it"
        " on its page first."
        if job.status is WorkOrderStatus.ASSIGNED
        else f"Nothing was saved. The work on {job.reference} is not under way any more.",
        details={"current_status": job.status},
    )


def check_job_of_message(quote: Quote, job: WorkOrderRecord) -> None:
    """The technician named another job in the same message."""
    named = {f"WO-{int(number)}" for number in _JOB.findall(quote.message.content)}
    if named and job.reference not in named:
        raise InvalidInputError(
            f"Nothing was saved. This message names {', '.join(sorted(named))} and not"
            f" {job.reference}. Ask the technician which job it is about."
        )


def is_saved(quote: Quote, update_type: WorkUpdateType, saved: Sequence[WorkUpdateRecord]) -> bool:
    for one in saved:
        if one.update_type is not update_type:
            continue
        # The same part can be used again later, but not by the same sentence.
        if update_type is not WorkUpdateType.PART_USED and plain(one.description) == plain(
            quote.text
        ):
            return True
        if one.created_at < quote.message.created_at:
            continue
        earlier = find_quote(one.description, [quote.message])
        if earlier is not None and earlier.start <= quote.start and quote.end <= earlier.end:
            return True
    return False


class SaveQuotedWork:
    """A part of a message is saved once for each kind, also when its answer is tried again."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        answered_message_id: UUID,
        wanted: WantedWork,
    ) -> SavedWork:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(conversation_id)
            job = job_to_write_to(uow, conversation, wanted.job)
            check_under_way(job)
            written = written_messages(uow, conversation_id, answered_message_id)
            saved = list(uow.work.updates(job.id))
        # All of them are checked before the first one is saved.
        found: list[tuple[Quote, Measured | None]] = []
        for text in wanted.texts:
            quote = find_quote(text, written)
            if quote is None:
                raise InvalidInputError(_NOT_THEIR_WORDS, details={"field": "text"})
            check_job_of_message(quote, job)
            found.append((quote, self._measured(quote, wanted)))
        if not found:
            raise InvalidInputError(_NOT_THEIR_WORDS, details={"field": "text"})

        entries = []
        for quote, measured in found:
            was_there = measured is None and is_saved(quote, wanted.update_type, saved)
            if not was_there:
                update = self._save(actor, job.id, quote, measured, wanted.update_type)
                was_there = update is None
                if update is not None:
                    saved.append(update)
            entries.append(
                QuotedWork(
                    text=quote.text,
                    value=None if measured is None else measured.value,
                    unit=None if measured is None else measured.unit,
                    was_there=was_there,
                )
            )
        return SavedWork(work_order_id=job.id, job=job.reference, entries=entries)

    @staticmethod
    def _measured(quote: Quote, wanted: WantedWork) -> Measured | None:
        if wanted.update_type is not WorkUpdateType.MEASUREMENT:
            if wanted.value is not None or wanted.unit is not None:
                raise InvalidInputError(
                    "Nothing was saved. Only a measurement has a value and a unit.",
                    details={"field": "value"},
                )
            return None
        measured = find_measurement(quote.text, wanted.value or "", wanted.unit or "")
        if measured is None:
            raise InvalidInputError(_NOT_MEASURED, details={"field": "value"})
        return measured

    def _save(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        quote: Quote,
        measured: Measured | None,
        update_type: WorkUpdateType,
    ) -> WorkUpdateRecord | None:
        """None: this number of the message was saved with other words around it."""
        place = f"{quote.start}-{quote.end}"
        if measured is not None:
            place = str(quote.start + measured.start)
        try:
            return AddWorkUpdate(self._open_unit_of_work).execute(
                actor,
                work_order_id,
                NewWorkUpdate(
                    update_type=update_type,
                    description=quote.text,
                    value=None if measured is None else measured.value,
                    unit=None if measured is None else measured.unit,
                ),
                idempotency_key=f"chat:{quote.message.id}:{work_order_id}:{update_type}:{place}",
            )
        except IdempotencyKeyReusedError:
            return None
