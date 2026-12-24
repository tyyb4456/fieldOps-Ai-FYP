"""A person's own conversations (Doc 09 §8). Nobody else can read them."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.dependencies.context import (
    CurrentActor,
    IdempotencyKey,
    RunLauncherDep,
    UnitOfWorkFactoryDep,
)
from app.api.pagination import decode_cursor, encode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.conversations.cards import PreparedActionOut
from app.api.v1.conversations.schemas import (
    ActionConfirm,
    ConversationDetails,
    ConversationOpen,
    ConversationOut,
    ConversationPage,
    ConversationRename,
    MessageOut,
    MessagePage,
    MessageSend,
)
from app.api.v1.conversations.stream import STREAM_RESPONSE, EventStream, stream_run
from app.application.conversations.actions import (
    Click,
    ConfirmPreparedAction,
    RefusePreparedAction,
)
from app.application.conversations.read import GetConversation, ListConversations, ListMessages
from app.application.conversations.rename import RenameConversation
from app.application.conversations.resolve import ConversationRequest, ResolveConversation
from app.application.conversations.run_ports import StartedRun
from app.application.conversations.runs import CancelRun
from app.application.conversations.send import RetryRun, SendMessage
from app.domain.conversations.enums import ConversationScope
from app.domain.organizations.enums import Role

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _per_hour(request: Request) -> int:
    limit: int = request.app.state.settings.messages_per_hour
    return limit


PerHour = Annotated[int, Depends(_per_hour)]
LastEventId = Annotated[
    int,
    Header(
        alias="Last-Event-ID",
        ge=0,
        le=2**31 - 1,
        description="The number of the last event that arrived. The stream continues after it.",
    ),
]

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
) -> ConversationDetails:
    """With the newest run. After a reload, the app sees here if an answer is being written."""
    return ConversationDetails.opened(GetConversation(uow).execute(actor, conversation_id))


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
    """The last messages, and with `cursor` the ones before them. Cards are among them, and show
    the state of now."""
    history = ListMessages(uow).execute(
        actor,
        conversation_id,
        before_id=decode_cursor(cursor),
        after_id=after_message_id,
        limit=limit,
    )
    earlier = history.earlier_from
    return MessagePage(
        items=[
            MessageOut.of(message, history.cards.get(message.id)) for message in history.messages
        ],
        next_cursor=None if earlier is None else encode_cursor(earlier),
        has_newer=history.has_newer,
    )


@router.post("/{conversation_id}/messages", response_class=EventStream, responses=STREAM_RESPONSE)
def send_message(
    conversation_id: UUID,
    body: MessageSend,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    launcher: RunLauncherDep,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> Response:
    """Saves the message and streams the answer. The answer goes on when the connection breaks:
    follow it again with the events of the run. The same key sends the same stream again."""
    run = SendMessage(uow, launcher, per_hour=per_hour).execute(
        actor, conversation_id, body.message, idempotency_key=idempotency_key
    )
    return stream_run(uow, actor, run)


@router.get(
    "/{conversation_id}/runs/{run_id}/events",
    response_class=EventStream,
    responses=STREAM_RESPONSE,
)
def follow_run(
    conversation_id: UUID,
    run_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    last_event_id: LastEventId = 0,
) -> Response:
    """The events of an answer, from the beginning or after `Last-Event-ID`. They are kept for a
    day after the answer has ended (`RUN_EVENTS_EXPIRED`)."""
    run = StartedRun(run_id=run_id, conversation_id=conversation_id)
    return stream_run(uow, actor, run, after=last_event_id)


@router.post("/{conversation_id}/runs/{run_id}/cancel")
def cancel_run(
    conversation_id: UUID,
    run_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> ConversationDetails:
    """Stops the answer at once. What was written so far stays. If it was already finished,
    nothing changes."""
    opened = CancelRun(uow).execute(actor, conversation_id, run_id, idempotency_key=idempotency_key)
    return ConversationDetails.opened(opened)


@router.post(
    "/{conversation_id}/runs/{run_id}/retry",
    response_class=EventStream,
    responses=STREAM_RESPONSE,
)
def retry_run(
    conversation_id: UUID,
    run_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    launcher: RunLauncherDep,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> Response:
    """Answers the same message again, with a new run, and streams it. Only for the newest
    answer, and only if it is not complete."""
    run = RetryRun(uow, launcher, per_hour=per_hour).execute(
        actor, conversation_id, run_id, idempotency_key=idempotency_key
    )
    return stream_run(uow, actor, run)


@router.post("/{conversation_id}/actions/{action_id}/confirm")
def confirm_action(
    conversation_id: UUID,
    action_id: UUID,
    body: ActionConfirm,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> PreparedActionOut:
    """Does what the card shows, with the same rules as the forms and without the assistant. The
    answer says what happened: look at `state`, it can be `failed`. A second click shows what the
    first one did. `STALE_VERSION`: the complaint has changed since the card was shown (for an
    admin's `decide_review`: the review, and for `release_assignment` and the cards of a
    technician: the job).
    `POSSIBLE_DUPLICATE`: a similar problem was reported since then. With both,
    nothing happened. Load the card again and let the person decide. A
    decision that was made elsewhere meanwhile ends the card as `failed` with
    `REVIEW_NOT_PENDING`, and a technician who cannot take the job any more ends it with
    `TECHNICIAN_NOT_ELIGIBLE` and the reasons in `not_eligible`. `add_files` answers
    `VALIDATION_FAILED` and stays open until the technician has added a file to the job."""
    return PreparedActionOut.of(
        ConfirmPreparedAction(uow).execute(
            actor,
            conversation_id,
            action_id,
            Click(
                expected_version=body.expected_version,
                seen_similar=frozenset(body.seen_similar_complaint_ids),
                customer_account_id=body.customer_account_id,
            ),
            idempotency_key=idempotency_key,
        )
    )


@router.post("/{conversation_id}/actions/{action_id}/refuse")
def refuse_action(
    conversation_id: UUID,
    action_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> PreparedActionOut:
    """The person does not want it. Nothing about the complaint changes."""
    return PreparedActionOut.of(
        RefusePreparedAction(uow).execute(
            actor, conversation_id, action_id, idempotency_key=idempotency_key
        )
    )
