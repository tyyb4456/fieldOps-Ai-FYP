"""A person's own conversations and their messages (Doc 09 §8.2, §8.3)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.ports import (
    ConversationFilter,
    ConversationRecord,
    MessageRecord,
)
from app.application.conversations.run_ports import RunRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import InvalidInputError
from app.domain.conversations.enums import ConversationScope
from app.domain.conversations.rules import ConversationAction
from app.domain.conversations.runs import RunAction, run_actions
from app.domain.organizations.enums import Role


class ListConversations:
    required_permission: ClassVar[Permission] = Permission.CONVERSATION_READ_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        *,
        area: Role | None = None,
        scope: ConversationScope | None = None,
        text: str | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[ConversationRecord]:
        """``area``: only those of this role. It is a filter and gives no access."""
        actor.require(self.required_permission)
        wanted = ConversationFilter(
            # The database cannot search for a zero character.
            role=area,
            scope=scope,
            text=(text or "").replace("\x00", "").strip() or None,
        )
        with self._open_unit_of_work(actor) as uow:
            return uow.conversations.page(wanted, after_id=after_id, limit=limit)


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenedConversation:
    conversation: ConversationRecord
    newest_run: RunRecord | None

    @property
    def allowed_actions(self) -> tuple[ConversationAction, ...]:
        """No second message while an answer is being written."""
        writing = self.newest_run is not None and self.newest_run.active
        return tuple(
            action
            for action in self.conversation.allowed_actions
            if not (writing and action is ConversationAction.SEND_MESSAGE)
        )

    @property
    def run_actions(self) -> tuple[RunAction, ...]:
        if self.newest_run is None:
            return ()
        may_send = ConversationAction.SEND_MESSAGE in self.conversation.allowed_actions
        return run_actions(self.newest_run.status, writable=may_send)


class GetConversation:
    required_permission: ClassVar[Permission] = Permission.CONVERSATION_READ_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, conversation_id: UUID) -> OpenedConversation:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return OpenedConversation(
                conversation=uow.conversations.get(conversation_id),
                newest_run=uow.runs.latest(conversation_id),
            )


@dataclass(frozen=True, slots=True, kw_only=True)
class MessageHistory:
    """Always the oldest first, as they are read on the screen."""

    messages: Sequence[MessageRecord]
    # The page before this one ends before this message. None: this is the beginning.
    earlier_from: UUID | None = None
    # Only when asked for what is new: there is even more.
    has_newer: bool = False


class ListMessages:
    """From the end backwards, or only what came after a message that the app knows."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_READ_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        *,
        before_id: UUID | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> MessageHistory:
        actor.require(self.required_permission)
        if before_id is not None and after_id is not None:
            raise InvalidInputError(
                "Ask for earlier messages or for new ones, not for both.",
                details={"field": "query.after_message_id"},
            )
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(conversation_id)
            if after_id is not None:
                newer = uow.conversations.messages_after(conversation.id, after_id, limit=limit + 1)
                return MessageHistory(messages=newer[:limit], has_newer=len(newer) > limit)
            found = uow.conversations.messages_before(conversation.id, before_id, limit=limit + 1)
            page = found[:limit]
            return MessageHistory(
                messages=page[::-1], earlier_from=page[-1].id if len(found) > limit else None
            )
