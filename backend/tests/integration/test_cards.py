"""Cards in conversations (Doc 12, Phase 5, Part D; ADR 0009, decisions 19 and 20)."""

from collections.abc import Callable, Sequence
from datetime import timedelta
from functools import partial
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.conversations.read import GetConversation, ListMessages
from app.application.conversations.resolve import ConversationRequest, ResolveConversation
from app.application.information_requests.answer import CancelInformationRequest
from app.application.reviews.cancellation_decisions import ApproveCancellation, RejectCancellation
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.report_decisions import AcceptReport, RequestReportChanges
from app.common.exceptions import InformationRequestNotOpenError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.enums import (
    CardType,
    ConversationScope,
    ConversationStatus,
    MessageType,
    RunEventType,
)
from app.domain.information_requests.enums import InformationRequestKind, InformationRequestStatus
from app.domain.information_requests.rules import QuestionAction
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import CompletionOutcome
from app.infrastructure.database.models import (
    Conversation,
    Message,
)
from app.infrastructure.repositories.conversations import SqlConversationRepository
from tests.integration.signin import invite
from tests.integration.test_closing import Closing
from tests.integration.test_conversations import Chats, _both_roles
from tests.integration.test_intake import Http, key, make_intake, together
from tests.integration.test_runs import Talk
from tests.integration.test_work import INCOMPLETE, NOT_FIXED
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
S = ConversationScope
K = InformationRequestKind
Q = InformationRequestStatus


class Cards:
    def __init__(self, play: Closing) -> None:
        self.play = play
        self.uow = play.uow
        self.session_factory = play.session_factory
        self.customer, self.admin = play.customer, play.admin
        self.technician = play.technician

    def open(self, actor: ActorContext, complaint_id: UUID, area: Role | None = None) -> UUID:
        """The chat of this person: about the job for a technician, else about the complaint."""
        is_job = actor.roles == {Role.TECHNICIAN}
        request = ConversationRequest(
            scope=S.WORK_ORDER if is_job else S.COMPLAINT,
            area=area,
            complaint_id=None if is_job else complaint_id,
            work_order_id=self.play.order(complaint_id).id if is_job else None,
        )
        opened = ResolveConversation(self.uow).execute(actor, request, idempotency_key=key())
        return opened.conversation.id

    def read(self, actor: ActorContext, conversation_id: UUID) -> list[Any]:
        """The cards of a chat as this person sees them now."""
        history = ListMessages(self.uow).execute(actor, conversation_id, limit=100)
        return [history.cards[one.id] for one in history.messages if one.card is not None]

    def titles(self, conversation_id: UUID) -> list[str]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(Message.content)
                    .where(
                        Message.conversation_id == conversation_id,
                        Message.message_type == MessageType.CARD,
                    )
                    .order_by(Message.sequence)
                )
            )

    def pinned(self, actor: ActorContext, conversation_id: UUID) -> Sequence[Any]:
        return GetConversation(self.uow).execute(actor, conversation_id).pinned

    def colleague(self) -> ActorContext:
        user_id = invite(self.session_factory, self.play.world, Role.CUSTOMER).user_id
        return self.play.world.person(Role.CUSTOMER, user_id=user_id)

    def count(self, model: Any = Message) -> int:
        with self.session_factory() as session:
            return session.scalar(select(func.count()).select_from(model)) or 0

    def activity(self, conversation_id: UUID) -> Any:
        with self.session_factory() as session:
            row = session.get_one(Conversation, conversation_id)
            return row.last_activity_at, row.version


@pytest.fixture
def cards(session_factory: Factory, org_a: World) -> Cards:
    return Cards(Closing(make_intake(session_factory, org_a)))


# --- What the customer is told ------------------------------------------------------------


def test_the_customer_is_told_every_step_from_the_approval_to_the_end(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.intake.create().complaint_id
    chat = cards.open(cards.customer, complaint_id)
    assert cards.titles(chat) == []

    play.intake.decide(ApproveComplaint, complaint_id, None)
    play.play()
    play.assign(complaint_id)
    play.start(complaint_id)
    play.release(complaint_id)
    play.play()
    play.assign(complaint_id)
    play.start(complaint_id)
    play.submit(complaint_id)
    play.decide(AcceptReport, complaint_id)
    play.play()
    play.confirm(complaint_id)
    play.reopen(complaint_id)
    play.intake.decide(RejectComplaint, complaint_id, "It is another machine.")

    assert cards.titles(chat) == [
        "We accepted your complaint.",
        "A technician has the job.",
        "The technician has started.",
        "We are looking for another technician.",
        "A technician has the job.",
        "The technician has started.",
        "Is it fixed?",
        "The complaint is completed.",
        "The complaint is open again.",
        "We did not open the complaint again.",
    ]
    shown = cards.read(cards.customer, chat)
    assert {card.status for card in shown if card.type is CardType.STATUS_UPDATE} == {C.COMPLETED}
    assert shown[-1].summary == "It is another machine."


@pytest.mark.parametrize(
    ("start", "act", "title"),
    [
        (C.PENDING_ADMIN_REVIEW, "reject", "We did not accept your complaint."),
        (C.PENDING_ADMIN_REVIEW, "cancel", "The complaint is cancelled."),
        (C.ASSIGNED, "admin_cancel", "The complaint is cancelled."),
        (C.AWAITING_CUSTOMER_CONFIRMATION, "time_out", "We closed the complaint."),
        (C.AWAITING_CUSTOMER_CONFIRMATION, "not_fixed", "The complaint is open again."),
    ],
)
def test_how_it_can_also_end(cards: Cards, start: C, act: str, title: str) -> None:
    play = cards.play
    complaint_id = play.at(start)
    chat = cards.open(cards.customer, complaint_id)
    before = len(cards.titles(chat))

    acts: dict[str, Callable[[], Any]] = {
        "reject": lambda: play.intake.decide(RejectComplaint, complaint_id, "Not ours."),
        "cancel": lambda: play.cancel(complaint_id),
        "admin_cancel": lambda: play.admin_cancel(complaint_id),
        "time_out": lambda: play.time_out(complaint_id),
        "not_fixed": lambda: play.confirm(
            complaint_id, CompletionOutcome.NOT_FIXED, comment="It still leaks."
        ),
    }
    acts[act]()

    assert cards.titles(chat)[before:] == [title]


def test_a_completed_complaint_can_be_reopened_only_from_its_newest_card(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.finished()
    chat = cards.open(cards.customer, complaint_id)
    play.confirm(complaint_id)

    (_, done) = cards.read(cards.customer, chat)
    assert done.reopen_deadline == play.details(complaint_id).reopen_deadline is not None

    play.reopen(complaint_id)
    assert all(card.reopen_deadline is None for card in cards.read(cards.customer, chat))
    play.play()
    play.second_pass(complaint_id)
    play.confirm(complaint_id)
    deadlines = [card.reopen_deadline for card in cards.read(cards.customer, chat)]
    assert [value is not None for value in deadlines] == [False] * (len(deadlines) - 1) + [True]

    long_ago = play.intake.row(complaint_id).completed_at
    assert long_ago is not None
    play.intake.set(complaint_id, completed_at=long_ago - timedelta(days=400))
    assert cards.read(cards.customer, chat)[-1].reopen_deadline is None


def test_a_request_to_cancel_shows_the_answer_of_the_admin(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.started()
    chat = cards.open(cards.customer, complaint_id)

    play.ask_to_cancel(complaint_id)
    (asked,) = cards.read(cards.customer, chat)
    assert (asked.title, asked.status) == ("Request to cancel", ApprovalStatus.PENDING)
    assert (asked.summary, asked.reply) == ("We bought a new one.", None)

    play.answer_cancellation(RejectCancellation, complaint_id, "They are nearly done.")
    (refused,) = cards.read(cards.customer, chat)
    assert (refused.status, refused.reply) == (ApprovalStatus.REJECTED, "They are nearly done.")

    play.ask_to_cancel(complaint_id)
    play.answer_cancellation(ApproveCancellation, complaint_id)
    last = cards.read(cards.customer, chat)
    assert [card.title for card in last] == [
        "Request to cancel",
        "Request to cancel",
        "The complaint is cancelled.",
    ]
    assert [card.status for card in last] == [
        ApprovalStatus.REJECTED,
        ApprovalStatus.APPROVED,
        C.CANCELLED,
    ]


# --- Questions ----------------------------------------------------------------------------


def test_a_question_is_shown_with_its_answer(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.intake.create().complaint_id
    chat = cards.open(cards.customer, complaint_id)
    play.intake.decide(RequestComplaintChanges, complaint_id, "Which room?")

    (asked,) = cards.read(cards.customer, chat)
    assert (asked.type, asked.title) == (CardType.INFORMATION_REQUEST, "We have a question")
    assert asked.question.prompt == "Which room?"
    assert asked.question.allowed_actions == [QuestionAction.ANSWER]
    assert asked.answer is None

    play.intake.answer(asked.entity_id)
    (answered,) = cards.read(cards.customer, chat)
    assert answered.question.status is Q.ANSWERED
    assert answered.question.allowed_actions == []
    assert answered.answer.answers == {"details": "Room 204."}
    with pytest.raises(InformationRequestNotOpenError):
        play.intake.answer(asked.entity_id)


def test_a_withdrawn_question_has_no_buttons(cards: Cards) -> None:
    complaint_id, request_id = cards.play.intake.asked()
    chat = cards.open(cards.customer, complaint_id)

    CancelInformationRequest(cards.uow).execute(
        cards.admin, request_id, reason="Not needed.", idempotency_key=key()
    )

    (card,) = cards.read(cards.customer, chat)
    assert card.question.status is Q.CANCELLED
    assert (card.question.allowed_actions, card.answer) == ([], None)


def test_a_technician_gets_only_their_own_questions(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.started()
    of_customer = cards.open(cards.customer, complaint_id)
    of_technician = cards.open(cards.technician, complaint_id)

    play.submit(complaint_id, INCOMPLETE)
    play.play()
    (missing,) = cards.read(cards.technician, of_technician)
    assert missing.question.kind is K.COMPLETION_DETAILS
    assert missing.question.allowed_actions == [QuestionAction.ANSWER]

    play.submit(complaint_id)
    play.decide(RequestReportChanges, complaint_id, "Which line?")
    old, back = cards.read(cards.technician, of_technician)
    assert old.question.status is not Q.OPEN
    assert (back.question.kind, back.question.prompt) == (K.REPORT_CORRECTION, "Which line?")
    assert cards.titles(of_customer) == []


def test_after_losing_the_job_a_technician_no_longer_sees_what_was_asked(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.started()
    chat = cards.open(cards.technician, complaint_id)
    play.submit(complaint_id, INCOMPLETE)
    play.play()

    play.release(complaint_id)

    (card,) = cards.read(cards.technician, chat)
    assert (card.title, card.question, card.answer) == (
        "Something is missing in your report",
        None,
        None,
    )


# --- The first opening --------------------------------------------------------------------


def test_open_questions_come_with_the_first_opening_and_only_once(cards: Cards) -> None:
    play = cards.play
    complaint_id, _ = play.intake.asked()

    chat = cards.open(cards.customer, complaint_id)
    again = cards.open(cards.customer, complaint_id)

    assert chat == again
    assert cards.titles(chat) == ["We have a question"]
    # An admin is not asked, and a new problem has no questions.
    assert cards.titles(cards.open(cards.admin, complaint_id)) == []
    new = ResolveConversation(cards.uow).execute(
        cards.customer, ConversationRequest(scope=S.COMPLAINT), idempotency_key=key()
    )
    assert cards.titles(new.conversation.id) == []


def test_an_answered_question_does_not_come_with_a_new_chat(cards: Cards) -> None:
    complaint_id, request_id = cards.play.intake.asked()
    cards.play.intake.answer(request_id)

    assert cards.titles(cards.open(cards.customer, complaint_id)) == []


def test_opening_while_a_question_is_asked_shows_it_once(cards: Cards) -> None:
    play = cards.play
    for _ in range(5):
        complaint_id = play.intake.create(confirm_not_duplicate=True).complaint_id
        results = together(
            partial(cards.open, cards.customer, complaint_id),
            partial(cards.open, cards.customer, complaint_id),
            partial(play.intake.decide, RequestComplaintChanges, complaint_id, "Which room?"),
        )

        assert not [one for one in results if isinstance(one, Exception)]
        assert results[0] == results[1]
        assert cards.titles(results[0]) == ["We have a question"]


# --- Together, once, and only in chats that exist -----------------------------------------


def test_without_a_chat_there_is_no_card_and_no_new_chat(cards: Cards) -> None:
    play = cards.play
    before = cards.count(), cards.count(Conversation)

    complaint_id = play.finished()
    play.confirm(complaint_id)

    assert (cards.count(), cards.count(Conversation)) == before


def test_a_closed_chat_gets_no_card(cards: Cards) -> None:
    complaint_id = cards.play.intake.create().complaint_id
    chat = cards.open(cards.customer, complaint_id)
    with cards.session_factory.begin() as session:
        session.get_one(Conversation, chat).status = ConversationStatus.CLOSED

    cards.play.intake.decide(ApproveComplaint, complaint_id)

    assert cards.titles(chat) == []


@pytest.mark.parametrize("fails", ["the card", "the rest"])
def test_the_card_and_the_change_are_saved_together_or_not_at_all(
    cards: Cards, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    play = cards.play
    complaint_id = play.intake.create().complaint_id
    chat = cards.open(cards.customer, complaint_id)
    before = play.intake.counts(), cards.activity(chat)
    real = SqlConversationRepository.add_message

    def broken(self: Any, *args: Any) -> None:
        if fails == "the rest":
            real(self, *args)
        raise RuntimeError("the power went out")

    monkeypatch.setattr(SqlConversationRepository, "add_message", broken)
    for decide in (ApproveComplaint, RequestComplaintChanges):
        with pytest.raises(RuntimeError, match="power"):
            play.intake.decide(decide, complaint_id)
        assert play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW
        assert (play.intake.counts(), cards.activity(chat)) == before
        assert cards.titles(chat) == []

    monkeypatch.setattr(SqlConversationRepository, "add_message", real)
    play.intake.decide(ApproveComplaint, complaint_id)
    assert cards.titles(chat) == ["We accepted your complaint."]


def test_a_repeated_request_posts_nothing_more(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.intake.create().complaint_id
    chat = cards.open(cards.customer, complaint_id)
    review = play.intake.review(complaint_id)
    decide: Callable[[], Any] = partial(
        play.intake.decide, ApproveComplaint, complaint_id, key=key(), version=review.version
    )

    together(decide, decide, decide)
    decide()
    play.play()  # Handles every event twice.

    assert cards.titles(chat) == ["We accepted your complaint."]


def test_the_database_refuses_a_second_card_for_the_same_thing(cards: Cards) -> None:
    complaint_id, request_id = cards.play.intake.asked()
    chat = cards.open(cards.customer, complaint_id)

    for values in (
        {"card_type": CardType.INFORMATION_REQUEST, "information_request_id": request_id},
        {"card_type": CardType.INFORMATION_REQUEST},
        {"card_type": None},
        {"card_type": CardType.STATUS_UPDATE, "information_request_id": request_id},
    ):
        with (
            pytest.raises(Exception, match="messages"),
            cards.session_factory.begin() as session,
        ):
            session.add(
                Message(
                    organization_id=cards.play.world.organization_id,
                    conversation_id=chat,
                    sequence=50,
                    message_type=MessageType.CARD,
                    content="Again",
                    **values,
                )
            )


def test_a_card_is_news_but_does_not_break_a_rename(cards: Cards) -> None:
    complaint_id = cards.play.intake.create().complaint_id
    chat = cards.open(cards.customer, complaint_id)
    used, version = cards.activity(chat)

    cards.play.intake.decide(ApproveComplaint, complaint_id)

    assert cards.activity(chat)[0] > used
    assert cards.activity(chat)[1] == version
    record = GetConversation(cards.uow).execute(cards.customer, chat).conversation
    assert record.preview == "We accepted your complaint."


def test_a_running_answer_says_that_a_card_came(cards: Cards) -> None:
    talk = Talk(Chats(cards.play))
    complaint_id = cards.play.intake.create().complaint_id
    chat = cards.open(cards.customer, complaint_id)
    run = talk.send(chat, actor=cards.customer)
    talk.responder.script = (
        "One ",
        partial(cards.play.intake.decide, ApproveComplaint, complaint_id),
        "two.",
    )

    talk.work()

    events = talk.events(run, actor=cards.customer)
    (posted,) = [event for event in events if event.type is RunEventType.CARD_POSTED]
    assert events[-1].type is RunEventType.MESSAGE_COMPLETED
    question, card, answer = talk.history(chat, cards.customer)
    assert posted.payload == {"message_id": str(card.id), "card_type": "status_update"}
    assert [one.type for one in (question, card, answer)] == [
        MessageType.USER,
        MessageType.CARD,
        MessageType.ASSISTANT,
    ]
    assert answer.content == "One two."


# --- Who sees what ------------------------------------------------------------------------


def test_each_member_of_the_account_has_the_card_in_their_own_chat(
    cards: Cards, org_b: World
) -> None:
    play = cards.play
    colleague = cards.colleague()
    complaint_id = play.intake.create().complaint_id
    other_id = play.intake.create(confirm_not_duplicate=True).complaint_id
    mine = cards.open(cards.customer, complaint_id)
    theirs = cards.open(colleague, complaint_id)
    of_admin = cards.open(cards.admin, complaint_id)
    of_other = cards.open(cards.customer, other_id)
    with cards.session_factory() as session:
        foreign = session.scalars(
            select(Conversation.id).where(Conversation.organization_id == org_b.organization_id)
        ).all()

    play.intake.decide(RequestComplaintChanges, complaint_id, "Which room?")

    for actor, chat in ((cards.customer, mine), (colleague, theirs)):
        (card,) = cards.read(actor, chat)
        assert card.question.allowed_actions == [QuestionAction.ANSWER]
    assert [cards.titles(chat) for chat in (of_admin, of_other, *foreign)] == [[]] * (
        2 + len(foreign)
    )

    play.intake.answer(card.entity_id, actor=colleague)
    (card,) = cards.read(cards.customer, mine)
    assert (card.question.allowed_actions, card.answer.answered_by) == ([], "New Person")


def test_an_admin_who_is_a_customer_has_no_more_rights_in_the_chat_of_a_customer(
    cards: Cards,
) -> None:
    both = _both_roles(Chats(cards.play))
    complaint_id, _ = cards.play.intake.asked()
    as_customer = cards.open(both, complaint_id, Role.CUSTOMER)
    as_admin = cards.open(both, complaint_id, Role.ADMIN)

    (card,) = cards.read(both, as_customer)

    assert card.question.allowed_actions == [QuestionAction.ANSWER]
    assert cards.read(both, as_admin) == []
    assert cards.pinned(both, as_customer) == ()


def test_a_card_of_another_organization_cannot_be_linked(cards: Cards, org_b: World) -> None:
    _, request_id = cards.play.intake.asked()

    with (
        pytest.raises(Exception, match="fk_messages_information_request_id"),
        cards.session_factory.begin() as session,
    ):
        session.add(
            Message(
                organization_id=org_b.organization_id,
                conversation_id=org_b.ids[Conversation],
                sequence=50,
                message_type=MessageType.CARD,
                card_type=CardType.INFORMATION_REQUEST,
                information_request_id=request_id,
                content="Not theirs",
            )
        )


# --- Pinned cards -------------------------------------------------------------------------


def test_an_admin_sees_what_waits_for_a_decision_now(cards: Cards) -> None:
    play = cards.play
    complaint_id = play.intake.create().complaint_id
    chat = cards.open(cards.admin, complaint_id)

    def types() -> list[ApprovalType]:
        return [review.approval_type for review in cards.pinned(cards.admin, chat)]

    assert types() == [ApprovalType.COMPLAINT_REVIEW]
    play.intake.decide(ApproveComplaint, complaint_id)
    assert types() == []
    play.play()
    assert types() == [ApprovalType.ASSIGNMENT_REVIEW]
    play.assign(complaint_id)
    play.start(complaint_id)
    play.ask_to_cancel(complaint_id)
    play.submit(complaint_id, NOT_FIXED)
    assert types() == [ApprovalType.CANCELLATION_REQUEST, ApprovalType.REPORT_REVIEW]
    # They are not messages, and a chat about no complaint has none.
    assert cards.titles(chat) == []
    general = ResolveConversation(cards.uow).execute(
        cards.admin, ConversationRequest(scope=S.GENERAL), idempotency_key=key()
    )
    assert cards.pinned(cards.admin, general.conversation.id) == ()


def test_nobody_else_gets_pinned_cards(cards: Cards) -> None:
    complaint_id = cards.play.reported()
    for actor in (cards.customer, cards.technician):
        assert cards.pinned(actor, cards.open(actor, complaint_id)) == ()
    assert len(cards.pinned(cards.admin, cards.open(cards.admin, complaint_id))) == 1


# --- Over HTTP ----------------------------------------------------------------------------


def test_cards_over_http(signed_in_app: FastAPI, cards: Cards) -> None:
    play = cards.play
    http = Http(signed_in_app, play.world)
    complaint_id = play.intake.create().complaint_id
    body = {"scope": "complaint", "complaint_id": str(complaint_id)}
    chat = http(Role.CUSTOMER, "/conversations", body).json()["conversation_id"]
    of_admin = http(Role.ADMIN, "/conversations", body).json()["conversation_id"]

    pinned = http(Role.ADMIN, f"/conversations/{of_admin}").json()["pinned_cards"]
    review = play.intake.review(complaint_id)
    assert [{k: card[k] for k in ("card_type", "entity", "review_kind")} for card in pinned] == [
        {
            "card_type": "approval_request",
            "entity": {"type": "approval_request", "id": str(review.id)},
            "review_kind": "initial",
        }
    ]
    assert http(Role.CUSTOMER, f"/conversations/{chat}").json()["pinned_cards"] == []

    play.intake.decide(RequestComplaintChanges, complaint_id, "Which room?")
    (message,) = http(Role.CUSTOMER, f"/conversations/{chat}/messages").json()["items"]
    assert (message["type"], message["content"]) == ("card", "We have a question")
    card = message["card"]
    assert card["card_type"] == "information_request"
    assert card["request"]["allowed_actions"] == ["answer"]

    answered = http(
        Role.CUSTOMER,
        f"/information-requests/{card['entity']['id']}/responses",
        {"answers": {"details": "Room 204."}},
    )
    assert answered.status_code < 300
    play.intake.decide(ApproveComplaint, complaint_id, None)
    first, second = http(Role.CUSTOMER, f"/conversations/{chat}/messages").json()["items"]
    assert first["card"]["request"]["allowed_actions"] == []
    (line,) = first["card"]["answer"]["lines"]
    assert (line["key"], line["value"]) == ("details", "Room 204.")
    assert second["card"]["card_type"] == "status_update"
    assert second["card"]["entity"] == {"type": "complaint", "id": str(complaint_id)}
    assert second["card"]["status"] == "approved"


def test_a_message_and_a_card_at_the_same_time_both_arrive(cards: Cards) -> None:
    talk = Talk(Chats(cards.play))
    for _ in range(5):
        complaint_id = cards.play.intake.create(confirm_not_duplicate=True).complaint_id
        chat = cards.open(cards.customer, complaint_id)

        results = together(
            partial(talk.send, chat, actor=cards.customer),
            partial(cards.play.intake.decide, ApproveComplaint, complaint_id),
        )

        assert not [one for one in results if isinstance(one, Exception)]
        assert {one.type for one in talk.history(chat, cards.customer)} == {
            MessageType.USER,
            MessageType.CARD,
        }
