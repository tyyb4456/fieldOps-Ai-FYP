"""A person's own conversations (Doc 09 §8). Nobody else can read them."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.conversations.schemas import (
    ConversationOpen,
    ConversationOut,
    ConversationPage,
    ConversationRename,
    MessageOut,
    MessagePage,
)
from app.application.conversations.read import GetConversation, ListConversations, ListMessages
from app.application.conversations.rename import RenameConversation
from app.application.conversations.resolve import ConversationRequest, ResolveConversation
from app.domain.conversations.enums import ConversationScope
from app.domain.organizations.enums import Role

router = APIRouter(prefix="/conversations", tags=["conversations"])

_OPENED: dict[int | str, dict[str, Any]] = {
    200: {"description": "The conversation that the person already had about it."},
    201: {"model": ConversationOut, "description": "A new conversation."},
}


@router.post("", responses=_OPENED)
def open_conversation(
    body: ConversationOpen,
    response: Response,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> ConversationOut:
    """With a complaint or a job, the same conversation comes back every time. A general one,
    and one about a new problem, is always new."""
    resolved = ResolveConversation(uow).execute(
        actor, ConversationRequest(**body.model_dump()), idempotency_key=idempotency_key
    )
    response.status_code = status.HTTP_201_CREATED if resolved.created else status.HTTP_200_OK
    return ConversationOut.of(resolved.conversation)


@router.get("")
def list_conversations(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    area: Role | None = None,
    scope: ConversationScope | None = None,
    q: SearchText = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> ConversationPage:
    """The last used first. `area` limits the list to one of the person's roles. `q` searches
    the person's own names and the reference of the complaint or job."""
    rows = ListConversations(uow).execute(
        actor, area=area, scope=scope, text=q, after_id=decode_cursor(cursor), limit=limit + 1
    )
    return ConversationPage(
        items=[ConversationOut.of(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.get("/{conversation_id}")
def get_conversation(
    conversation_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> ConversationOut:
    return ConversationOut.of(GetConversation(uow).execute(actor, conversation_id))


@router.patch("/{conversation_id}")
def rename_conversation(
    conversation_id: UUID,
    body: ConversationRename,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
) -> ConversationOut:
    return ConversationOut.of(
        RenameConversation(uow).execute(
            actor, conversation_id, body.title, expected_version=body.expected_version
        )
    )


@router.get("/{conversation_id}/messages")
def list_messages(
    conversation_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    cursor: str | None = None,
    after_message_id: Annotated[
        UUID | None, Query(description="Only what came after this message.")
    ] = None,
    limit: Limit = 25,
) -> MessagePage:
    """The last messages, and with `cursor` the ones before them."""
    history = ListMessages(uow).execute(
        actor,
        conversation_id,
        before_id=decode_cursor(cursor),
        after_id=after_message_id,
        limit=limit,
    )
    earlier = history.earlier_from
    return MessagePage(
        items=[MessageOut.of(message) for message in history.messages],
        next_cursor=None if earlier is None else encode_cursor(earlier),
        has_newer=history.has_newer,
    )
