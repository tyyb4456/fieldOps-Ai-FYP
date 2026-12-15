"""A name that the person chooses for one of their conversations."""

from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.ports import ConversationRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import ConversationReadOnlyError
from app.domain.conversations.rules import ConversationAction, check_title


class RenameConversation:
    """Without a title, the automatic name is shown again."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        title: str | None,
        *,
        expected_version: int,
    ) -> ConversationRecord:
        actor.require(self.required_permission)
        title = check_title(title)
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(conversation_id)
            if ConversationAction.RENAME not in conversation.allowed_actions:
                raise ConversationReadOnlyError()
            renamed = uow.conversations.rename(
                conversation_id, title, expected_version=expected_version
            )
            uow.commit()
            return renamed
