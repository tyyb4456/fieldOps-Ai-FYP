"""Following and stopping a run."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.ending import end_run
from app.application.conversations.read import OpenedConversation
from app.application.conversations.run_ports import RunEvent
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import RunEventsExpiredError
from app.domain.conversations.enums import RunOutcome
from app.domain.conversations.runs import LAST_EVENTS

EVENTS_AT_ONCE = 500


@dataclass(frozen=True, slots=True, kw_only=True)
class RunEvents:
    events: Sequence[RunEvent]
    # Nothing more will come after these.
    ended: bool


class ReadRunEvents:
    """The saved events after a number. The stream asks again and again, so somebody who loses
    the conversation in the middle of an answer gets no more of it."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_READ_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, conversation_id: UUID, run_id: UUID, *, after: int
    ) -> RunEvents:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            uow.conversations.get(conversation_id)
            # Before the events: if it has ended now, they are all there.
            run = uow.runs.get(conversation_id, run_id)
            if run.events_deleted:
                raise RunEventsExpiredError()
            events = uow.runs.events_after(run_id, after, limit=EVENTS_AT_ONCE)
        saw_last = bool(events) and events[-1].type in LAST_EVENTS
        return RunEvents(
            events=events, ended=saw_last or (not run.active and len(events) < EVENTS_AT_ONCE)
        )


class CancelRun:
    """Stops an answer at once. What was written so far stays as the message.

    If the answer is already finished, nothing changes, and that is no error: the person
    pressed the button a moment too late.
    """

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE
    _operation = "conversation.cancel_run"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, conversation_id: UUID, run_id: UUID, *, idempotency_key: str
    ) -> OpenedConversation:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"conversation_id": conversation_id, "run_id": run_id},
            )
            conversation = uow.conversations.get(conversation_id)
            uow.runs.get(conversation_id, run_id)
            if stored is None:
                end_run(uow, conversation_id, run_id, RunOutcome.CANCELLED)
                uow.idempotency.complete(
                    operation=self._operation, key=idempotency_key, resource_id=run_id, result={}
                )
            opened = OpenedConversation(
                conversation=conversation, newest_run=uow.runs.latest(conversation_id)
            )
            uow.commit()
            return opened
