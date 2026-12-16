"""Posting cards into the chats of other people (ADR 0009, decision 19).

Only use cases call this, in the transaction of the change that a card shows. So there is never
a card without its change, or the other way round. A card goes only into conversations that
exist: nobody gets an empty chat because of one. Reading them is in ``card_views``.
"""

from collections.abc import Sequence
from uuid import UUID, uuid4

from app.application.conversations.ports import CardLink, NewMessage
from app.application.information_requests.ports import InformationRequestRecord
from app.application.ports import UnitOfWork
from app.application.reviews.ports import ReviewRecord
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.cards import CANCELLATION_TITLE, QUESTION_TITLES, status_title
from app.domain.conversations.enums import CardType, MessageType, RunEventType
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.lifecycle import Operation
from app.domain.organizations.enums import Role

# A complaint has at most one open question of each kind.
_AT_MOST = 10


def _add(uow: UnitOfWork, conversation_id: UUID, title: str, card: CardLink) -> UUID:
    message_id = uuid4()
    uow.conversations.add_message(
        conversation_id, NewMessage(id=message_id, type=MessageType.CARD, content=title, card=card)
    )
    return message_id


def _post(uow: UnitOfWork, conversation_ids: Sequence[UUID], title: str, card: CardLink) -> None:
    """The conversations are locked already."""
    for conversation_id in conversation_ids:
        message_id = _add(uow, conversation_id, title, card)
        run = uow.runs.latest(conversation_id)
        if run is not None and run.active:
            # Somebody may be looking at this chat now. An answer that has just ended takes no
            # more events, and then the app finds the card with its next look.
            uow.runs.append(
                run.id,
                RunEventType.CARD_POSTED,
                {"message_id": str(message_id), "card_type": card.type.value},
            )


def post_status(
    uow: UnitOfWork,
    complaint_id: UUID,
    history_id: UUID,
    status: ComplaintStatus,
    operation: Operation,
) -> None:
    """For the customers. Admins see what waits for them as pinned cards, and a technician has
    only questions in the chat about a job."""
    title = status_title(status, operation)
    if title is None:
        return
    _post(
        uow,
        uow.conversations.lock_for_card(Role.CUSTOMER, complaint_id=complaint_id),
        title,
        CardLink(type=CardType.STATUS_UPDATE, status_history_id=history_id),
    )


def post_cancellation_request(uow: UnitOfWork, review: ReviewRecord) -> None:
    """The status of the complaint stays, so ``post_status`` says nothing about it."""
    _post(
        uow,
        uow.conversations.lock_for_card(Role.CUSTOMER, complaint_id=review.complaint_id),
        CANCELLATION_TITLE,
        CardLink(type=CardType.STATUS_UPDATE, approval_request_id=review.id),
    )


def _question(question: InformationRequestRecord) -> tuple[str, CardLink]:
    return QUESTION_TITLES[question.kind], CardLink(
        type=CardType.INFORMATION_REQUEST, information_request_id=question.id
    )


def post_question(uow: UnitOfWork, question: InformationRequestRecord) -> None:
    """Everybody of the customer account can answer, so it is in the chat of each of them. Only
    the one technician who was asked gets the others."""
    if question.addressee_role is Role.CUSTOMER:
        found = uow.conversations.lock_for_card(Role.CUSTOMER, complaint_id=question.complaint_id)
    elif question.work_order_id is not None:
        found = uow.conversations.lock_for_card(
            question.addressee_role,
            work_order_id=question.work_order_id,
            user_id=question.addressee_user_id,
        )
    else:
        raise RuntimeError("a question to a technician always has a work order")
    _post(uow, found, *_question(question))


def add_open_questions(
    uow: UnitOfWork,
    conversation_id: UUID,
    role: Role,
    *,
    complaint_id: UUID | None,
    work_order_id: UUID | None,
) -> None:
    """Into a new conversation: what was asked before it existed. The caller has locked the
    complaint, so no question can be asked in between."""
    if role is Role.ADMIN or complaint_id is None:
        return  # Nobody asks an admin, and about a new problem nothing was asked yet.
    questions = uow.information_requests.page(
        status=InformationRequestStatus.OPEN,
        complaint_id=complaint_id,
        work_order_id=work_order_id,
        addressee=role,
        limit=_AT_MOST,
    )
    for question in questions:
        _add(uow, conversation_id, *_question(question))
