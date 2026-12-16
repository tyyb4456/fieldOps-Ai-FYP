"""What a card shows to the person who reads it now.

Only its title is saved. Everything else is read each time from what the card points to, through
the same rules as on the screens. So an answered question has no buttons any more, and a
technician who lost a job no longer sees what was asked.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.conversations.actions import ActionView, read_actions
from app.application.conversations.ports import CardLink, ConversationRecord, MessageRecord
from app.application.information_requests.actions import for_reader
from app.application.information_requests.ports import AnsweredQuestion, InformationRequestRecord
from app.application.ports import UnitOfWork
from app.application.reviews.ports import ReviewRecord
from app.application.reviews.read import visible_types
from app.domain.approvals.enums import ApprovalStatus
from app.domain.complaints.enums import ComplaintStatus
from app.domain.complaints.rules import reopen_deadline
from app.domain.conversations.enums import CardType
from app.domain.organizations.enums import Role


class CardEntity(StrEnum):
    INFORMATION_REQUEST = "information_request"
    COMPLAINT = "complaint"
    APPROVAL_REQUEST = "approval_request"
    PREPARED_ACTION = "prepared_action"


@dataclass(frozen=True, slots=True, kw_only=True)
class CardView:
    type: CardType
    entity: CardEntity
    entity_id: UUID
    title: str
    # Of a question: with what the reader can do. None when they may not see it any more.
    question: InformationRequestRecord | None = None
    answer: AnsweredQuestion | None = None
    # What waits for a click. None when the person may not see its complaint any more.
    action: ActionView | None = None
    # The rest is only for a status card. The status is the one of the entity now.
    status: ComplaintStatus | ApprovalStatus | None = None
    version: int | None = None
    # Why, in the words of the person who did it.
    summary: str | None = None
    # Of a completed complaint, as long as the customer can open it again.
    reopen_deadline: datetime | None = None
    # What our team answered to a request to cancel.
    reply: str | None = None


def read_cards(
    uow: UnitOfWork,
    actor: ActorContext,
    conversation: ConversationRecord,
    messages: Sequence[MessageRecord],
) -> Mapping[UUID, CardView]:
    """By the ID of the message. ``uow`` and ``actor`` are limited to the role of the
    conversation: a person who is an admin too sees no more here."""
    links = [(message, message.card) for message in messages if message.card is not None]
    if not links:
        return {}
    questions = uow.information_requests.visible(
        [card.information_request_id for _, card in links if card.information_request_id]
    )
    answers = uow.information_requests.answers_to(list(questions))
    actions = read_actions(
        uow,
        actor,
        conversation,
        [card.prepared_action_id for _, card in links if card.prepared_action_id],
    )
    changes = uow.lifecycle.changes(
        [card.status_history_id for _, card in links if card.status_history_id]
    )
    complaint = (
        uow.lifecycle.get(conversation.complaint_id)
        if changes and conversation.complaint_id is not None
        else None
    )
    deadline = None if complaint is None else _reopen_until(uow, complaint)

    def view(title: str, card: CardLink) -> CardView:
        if card.information_request_id is not None:
            found = questions.get(card.information_request_id)
            return CardView(
                type=card.type,
                entity=CardEntity.INFORMATION_REQUEST,
                entity_id=card.information_request_id,
                title=title,
                question=None if found is None else for_reader(actor, found),
                answer=answers.get(card.information_request_id),
            )
        if card.prepared_action_id is not None:
            return CardView(
                type=card.type,
                entity=CardEntity.PREPARED_ACTION,
                entity_id=card.prepared_action_id,
                title=title,
                action=actions.get(card.prepared_action_id),
            )
        if card.approval_request_id is not None:
            return _cancellation(uow, title, card, card.approval_request_id)
        if card.status_history_id is None or complaint is None:
            raise RuntimeError("a status card is always in a chat about a complaint")
        change = changes[card.status_history_id]
        return CardView(
            type=card.type,
            entity=CardEntity.COMPLAINT,
            entity_id=complaint.id,
            title=title,
            status=complaint.status,
            version=complaint.version,
            summary=change.reason,
            # The complaint can only be completed if the newest change says so.
            reopen_deadline=deadline if change.is_newest else None,
        )

    return {message.id: view(message.content, card) for message, card in links}


def _reopen_until(uow: UnitOfWork, complaint: ComplaintRecord) -> datetime | None:
    deadline = reopen_deadline(
        complaint.status,
        complaint.completed_at,
        complaint.closed_by,
        window_days=uow.lifecycle.settings().reopen_window_days,
    )
    return deadline if deadline is not None and datetime.now(UTC) <= deadline else None


def _cancellation(uow: UnitOfWork, title: str, card: CardLink, review_id: UUID) -> CardView:
    """The customers of the account read this on the complaint too."""
    review = uow.reviews.get(review_id)
    decision = uow.reviews.decision(review_id)
    return CardView(
        type=card.type,
        entity=CardEntity.APPROVAL_REQUEST,
        entity_id=review_id,
        title=title,
        status=review.status,
        version=review.version,
        summary=review.reason,
        reply=review.closed_reason if decision is None else decision.reason,
    )


def pinned_reviews(
    uow: UnitOfWork, actor: ActorContext, conversation: ConversationRecord
) -> Sequence[ReviewRecord]:
    """What an admin must decide about the complaint of this chat, oldest first. It is never
    saved, so a decision of another admin removes it for everybody."""
    if conversation.role is not Role.ADMIN or conversation.complaint_id is None:
        return ()
    decides = visible_types(actor.in_role(conversation.role))
    return [
        review
        for review in uow.reviews.pending_for(conversation.complaint_id)
        if review.approval_type in decides
    ]
