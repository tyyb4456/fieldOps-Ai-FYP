"""Sending a message, and trying again. Both start a run (Doc 09 §8.4)."""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import ClassVar
from uuid import UUID, uuid4

from app.application.context import ActorContext
from app.application.conversations.ports import NewMessage
from app.application.conversations.run_ports import NewRun, RunLauncher, RunRecord, StartedRun
from app.application.limits import check_hourly
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import (
    ChatUnavailableError,
    ConversationReadOnlyError,
    RunInProgressError,
    RunNotRetryableError,
)
from app.domain.conversations.enums import MessageType, RunEventType
from app.domain.conversations.rules import ConversationAction
from app.domain.conversations.runs import MESSAGES_PER_HOUR, RunAction, check_message, run_actions

_HOUR = timedelta(hours=1)


class _Start:
    _operation: ClassVar[str]

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        launcher: RunLauncher,
        *,
        per_hour: int = MESSAGES_PER_HOUR,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._launcher = launcher
        self._per_hour = per_hour

    def _start(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        request: Mapping[str, object],
        choose_message: Callable[[UnitOfWork, UUID, RunRecord | None], UUID],
        *,
        idempotency_key: str,
    ) -> StartedRun:
        """``choose_message`` says which message is answered. It gets the newest run."""
        responder = self._launcher.responder_name
        if responder is None:
            raise ChatUnavailableError()
        if actor.user_id is None:
            raise RuntimeError("only a person sends a message")
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"conversation_id": conversation_id, **request},
            )
            conversation = uow.conversations.get(conversation_id)
            if stored is not None and stored.resource_id is not None:
                # Already started. The caller only follows it.
                return StartedRun(run_id=stored.resource_id, conversation_id=conversation_id)
            if ConversationAction.SEND_MESSAGE not in conversation.allowed_actions:
                raise ConversationReadOnlyError()
            if conversation.role not in self._launcher.roles:
                raise ChatUnavailableError()
            # Two tabs: the second one waits here, and then sees the run of the first.
            uow.conversations.lock(conversation_id)
            newest = uow.runs.latest(conversation_id)
            if newest is not None and newest.active:
                raise RunInProgressError(details={"run_id": str(newest.id)})
            now = datetime.now(UTC)
            check_hourly(
                uow.runs.times_since(actor.user_id, now - _HOUR),
                self._per_hour,
                "Too many messages in one hour.",
                now=now,
            )
            run = uow.runs.add(
                NewRun(
                    conversation_id=conversation_id,
                    user_message_id=choose_message(uow, actor.user_id, newest),
                    created_by_user_id=actor.user_id,
                    responder=responder,
                    request_id=actor.request_id,
                )
            )
            uow.runs.append(
                run.id,
                RunEventType.MESSAGE_STARTED,
                {
                    "message_id": str(run.answer_message_id),
                    "conversation_id": str(conversation_id),
                    "run_id": str(run.id),
                    "user_message_id": str(run.user_message_id),
                },
            )
            uow.idempotency.complete(
                operation=self._operation, key=idempotency_key, resource_id=run.id, result={}
            )
            uow.commit()
        started = StartedRun(run_id=run.id, conversation_id=conversation_id)
        # With the rights of the conversation's role only, also when the person has more roles.
        self._launcher.launch(actor.in_role(conversation.role), started)
        return started


class SendMessage(_Start):
    """Saves the message and starts an answer. The message stays, whatever happens to the
    answer."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE
    _operation = "conversation.send_message"

    def execute(
        self, actor: ActorContext, conversation_id: UUID, text: str, *, idempotency_key: str
    ) -> StartedRun:
        actor.require(self.required_permission)
        content = check_message(text)

        def save(uow: UnitOfWork, user_id: UUID, _newest: RunRecord | None) -> UUID:
            message = NewMessage(
                id=uuid4(), type=MessageType.USER, content=content, sender_user_id=user_id
            )
            uow.conversations.add_message(conversation_id, message)
            return message.id

        return self._start(
            actor, conversation_id, {"message": content}, save, idempotency_key=idempotency_key
        )


class RetryRun(_Start):
    """Answers the same message once more. What the first try has written stays."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE
    _operation = "conversation.retry_run"

    def execute(
        self, actor: ActorContext, conversation_id: UUID, run_id: UUID, *, idempotency_key: str
    ) -> StartedRun:
        actor.require(self.required_permission)

        def same(uow: UnitOfWork, _user_id: UUID, newest: RunRecord | None) -> UUID:
            run = uow.runs.get(conversation_id, run_id)
            is_newest = newest is not None and newest.id == run.id
            if not is_newest or RunAction.RETRY not in run_actions(run.status, writable=True):
                raise RunNotRetryableError()
            return run.user_message_id

        return self._start(
            actor, conversation_id, {"run_id": run_id}, same, idempotency_key=idempotency_key
        )
