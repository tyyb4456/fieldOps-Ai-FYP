"""What the assistant prepares and the customer confirms (Doc 12, Phase 6, Part C; ADR 0010)."""

import json
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update

from app.application.complaints.notes import AddComplaintNote
from app.application.context import ActorContext
from app.application.conversations.actions import (
    ActionView,
    Click,
    ConfirmPreparedAction,
    Place,
    PrepareCancellation,
    RefusePreparedAction,
)
from app.application.conversations.read import ListMessages
from app.application.reviews.complaint_decisions import ApproveComplaint, RequestComplaintChanges
from app.common.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    PreparedActionNotOpenError,
    StaleVersionError,
)
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.actions import (
    ActionButton,
    ActionEffect,
    ActionKind,
    ActionState,
    ActionStatus,
    EndReason,
)
from app.domain.conversations.enums import ConversationScope, RunEventType, ToolStatus
from app.domain.information_requests.enums import SubmittedVia
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import (
    ComplaintNote,
    Conversation,
    InformationResponse,
    PreparedAction,
)
from app.infrastructure.outbox.writer import SqlOutbox
from devtools.fake_model import Call
from tests.integration.signin import error_code, invite
from tests.integration.test_agent_runs import Assistant, stranger
from tests.integration.test_closing import Closing
from tests.integration.test_conversations import Chats
from tests.integration.test_endpoints import _second_customer
from tests.integration.test_intake import Http, make_intake, together
from tests.integration.world import World

pytestmark = pytest.mark.integration
C = ComplaintStatus
E = ActionEffect
S = ActionState
REASON = "Maine khud theek kar liya.\nShukriya!"
BOTH = (ActionButton.CONFIRM, ActionButton.REFUSE)


class Prepared(Assistant):
    """The assistant prepares, and the customer presses buttons."""

    def __init__(self, play: Closing) -> None:
        super().__init__(Chats(play))
        self.play = play
        self.intake = play.intake

    def chat(self, complaint_id: UUID | None = None) -> UUID:
        opened = self.chats.open(
            self.customer, ConversationScope.COMPLAINT, complaint_id=complaint_id
        )
        return opened.conversation.id

    def use(self, chat: UUID, tool: str, **arguments: object) -> Any:
        """What the model is told after it used the tool."""
        return self.say(chat, "Cancel it.", tool, **arguments)

    def use_note(self, chat: UUID, said: str, text: str) -> Any:
        return self.say(chat, said, "add_complaint_note", text=text)

    def say(self, chat: UUID, said: str, tool: str, **arguments: object) -> Any:
        self.last = self.ask(chat, [Call(tool, json.dumps(arguments))], ["Done."], text=said)
        return self.found()

    def cancel_it(self, chat: UUID, reason: str = REASON) -> ActionView:
        assert self.use(chat, "cancel_complaint", reason=reason)["done"] is False
        return self.cards(chat)[-1]

    def cards(self, chat: UUID, actor: ActorContext | None = None) -> list[ActionView]:
        history = ListMessages(self.uow).execute(actor or self.customer, chat, limit=100)
        return [view.action for view in history.cards.values() if view.action is not None]

    def confirm(self, chat: UUID, card: ActionView, **options: Any) -> ActionView:
        return ConfirmPreparedAction(self.uow).execute(
            options.get("actor", self.customer),
            chat,
            card.id,
            options.get("click", Click(expected_version=options.get("version", card.version))),
            idempotency_key=options.get("key", uuid4().hex),
        )

    def refuse(self, chat: UUID, card: ActionView, **options: Any) -> ActionView:
        return RefusePreparedAction(self.uow).execute(
            options.get("actor", self.customer),
            chat,
            card.id,
            idempotency_key=options.get("key", uuid4().hex),
        )

    def change(self, card: ActionView, **values: Any) -> None:
        with self.session_factory.begin() as session:
            session.execute(
                update(PreparedAction).where(PreparedAction.id == card.id).values(**values)
            )

    def saved(self, card: ActionView) -> PreparedAction:
        with self.session_factory() as session:
            return session.get_one(PreparedAction, card.id)

    def notes(self, complaint_id: UUID) -> list[str]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(ComplaintNote.body)
                    .where(ComplaintNote.complaint_id == complaint_id)
                    .order_by(ComplaintNote.created_at)
                )
            )

    def facts(self, chat: UUID) -> list[dict[str, str]]:
        """What the app tells the model about its cards, before the model does anything."""
        self.ask(chat, ["Yes."], text="And?")
        found: list[dict[str, str]] = json.loads(self.model.heard[0][-1].text).get(
            "your_cards_in_this_chat", []
        )
        return found


@pytest.fixture
def room(session_factory: Any, org_a: World) -> Prepared:
    return Prepared(Closing(make_intake(session_factory, org_a)))


# --- Preparing changes nothing --------------------------------------------------------------


def test_a_tool_only_puts_a_card_into_the_chat(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    before, counts = room.intake.row(complaint_id), room.intake.counts()

    told = room.use(chat, "cancel_complaint", reason=REASON)

    assert told == {
        "done": False,
        "result": "A card is in this chat now.",
        "button_that_the_customer_must_press": "Yes, cancel it",
        "what_happens_only_then": "The complaint is cancelled at once.",
    }
    after = room.intake.row(complaint_id)
    assert (after.status, after.version) == (before.status, before.version)
    counts["IdempotencyRecord"] += 1  # Of the message.
    assert room.intake.counts() == counts

    (card,) = room.cards(chat)
    assert (card.kind, card.state, card.effect) == (
        ActionKind.CANCEL_COMPLAINT,
        S.OPEN,
        E.CANCELLED,
    )
    assert card.title == f"Cancel complaint {after.reference}?"
    # Exactly what will be saved, with its line break.
    assert [(line.label, line.value) for line in card.lines] == [("Reason", REASON)]
    assert (card.version, card.buttons) == (after.version, BOTH)
    assert card.expires_at - card.created_at > timedelta(hours=23, minutes=59)

    posted = [
        one.payload
        for one in room.events(room.last, actor=room.customer)
        if one.type is RunEventType.CARD_POSTED
    ]
    assert [one["card_type"] for one in posted] == ["confirmation"]
    # The text of the customer is in the card, and not in the record of the tools.
    assert room.tools(room.last) == [("cancel_complaint", {}, ToolStatus.SUCCEEDED, None)]


@pytest.mark.parametrize("status", [C.REJECTED, C.CANCELLED, C.PENDING_REPORT_REVIEW, C.COMPLETED])
def test_what_is_not_possible_gets_no_card(room: Prepared, status: C) -> None:
    complaint_id = room.play.at(status)
    chat = room.chat(complaint_id)
    assert room.use(chat, "cancel_complaint", reason=REASON)["error"] == "COMPLAINT_STATE_CONFLICT"
    if status is not C.COMPLETED:
        told = room.use(chat, "reopen_complaint", reason=REASON)
        assert told["error"] == "COMPLAINT_STATE_CONFLICT"
    told = room.use(chat, "submit_requested_information", answer="Room 204")
    assert told["error"] == "INFORMATION_REQUEST_NOT_OPEN"
    assert room.cards(chat) == []


def test_too_late_to_open_again(room: Prepared) -> None:
    complaint_id = room.play.at(C.COMPLETED)
    room.intake.set(complaint_id, completed_at=datetime.now(UTC) - timedelta(days=400))
    chat = room.chat(complaint_id)
    assert room.use(chat, "reopen_complaint", reason=REASON)["error"] == "REOPEN_WINDOW_CLOSED"
    assert room.cards(chat) == []


def test_a_chat_about_one_complaint_changes_only_this_one(room: Prepared) -> None:
    first, second = room.play.at(C.PENDING_ADMIN_REVIEW), room.play.at(C.PENDING_ADMIN_REVIEW)
    other = room.intake.row(second).reference
    chat = room.chat(first)
    for tool, arguments in (
        ("cancel_complaint", {"reason": REASON}),
        ("add_complaint_note", {"text": "Cancel it."}),
    ):
        told = room.use(chat, tool, reference=other, **arguments)
        assert told["error"] == "VALIDATION_FAILED"
        assert room.intake.row(first).reference in told["message"]
    assert room.cards(chat) == []
    assert room.notes(second) == []

    # A chat that is about no complaint yet needs to know which one.
    general = room.chat()
    assert room.use(general, "cancel_complaint", reason=REASON)["error"] == "VALIDATION_FAILED"
    assert room.use(general, "cancel_complaint", reference=other, reason=REASON)["done"] is False
    (card,) = room.cards(general)
    assert room.confirm(general, card).effect is E.CANCELLED
    assert room.play.complaint_status(second) is C.CANCELLED
    assert room.play.complaint_status(first) is C.PENDING_ADMIN_REVIEW


def test_nothing_is_prepared_for_others(room: Prepared, org_b: World) -> None:
    _, account = _second_customer(room.session_factory, room.chats.world)
    foreign = room.intake.create(actor=stranger(room, account), asset_id=None)
    elsewhere = make_intake(room.session_factory, org_b).create()
    general = room.chat()
    reference = room.intake.row(foreign.complaint_id).reference
    told = room.use(general, "cancel_complaint", reference=reference, reason=REASON)
    assert told["error"] == "NOT_FOUND"
    # Also when somebody goes past the tool.
    run = room.send(general, actor=room.customer)
    place = Place(conversation_id=general, run_id=run.run_id)
    for complaint_id in (foreign.complaint_id, elsewhere.complaint_id):
        with pytest.raises(NotFoundError):
            PrepareCancellation(room.uow).execute(room.customer, place, complaint_id, reason=REASON)
    assert room.cards(general) == []


def test_an_answer_that_was_stopped_leaves_no_card(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    run = room.send(chat, actor=room.customer)
    room.cancel(run, actor=room.customer)
    with pytest.raises(ConflictError, match="stopped"):
        PrepareCancellation(room.uow).execute(
            room.customer,
            Place(conversation_id=chat, run_id=run.run_id),
            complaint_id,
            reason=REASON,
        )
    assert room.cards(chat) == []


# --- One open card --------------------------------------------------------------------------


def test_a_new_card_takes_the_place_of_the_old_one(room: Prepared) -> None:
    chat = room.chat(room.play.at(C.PENDING_ADMIN_REVIEW))
    old = room.cancel_it(chat)
    assert room.use(chat, "cancel_complaint", reason=REASON)["result"].startswith("The same card")
    assert len(room.cards(chat)) == 1

    new = room.cancel_it(chat, "We bought a new one.")
    first, second = room.cards(chat)
    assert (first.id, first.state, first.end_reason) == (old.id, S.ENDED, EndReason.REPLACED)
    assert (first.buttons, second.id, second.state) == ((), new.id, S.OPEN)
    for press in (room.confirm, room.refuse):
        with pytest.raises(PreparedActionNotOpenError):
            press(chat, old)
    assert new.complaint_id is not None
    assert room.intake.row(new.complaint_id).status is C.PENDING_ADMIN_REVIEW


def test_trying_again_gives_no_second_card(room: Prepared) -> None:
    chat = room.chat(room.play.at(C.PENDING_ADMIN_REVIEW))
    call = Call("cancel_complaint", json.dumps({"reason": REASON}))
    run = room.ask(chat, [call], [RuntimeError("the model broke")], text="Cancel it.")
    assert room.row(run).status == "failed"
    room.model.turns = [[call], ["Press the button."]]
    room.retry(run, actor=room.customer)
    room.work()
    assert [card.state for card in room.cards(chat)] == [S.OPEN]


def test_after_a_day_it_has_ended(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    room.change(card, expires_at=datetime.now(UTC) - timedelta(seconds=1))

    (shown,) = room.cards(chat)
    assert (shown.state, shown.end_reason, shown.buttons) == (S.ENDED, EndReason.EXPIRED, ())
    for press in (room.confirm, room.refuse):
        with pytest.raises(PreparedActionNotOpenError):
            press(chat, card)
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW
    # The same can be prepared again, and it is a new card.
    assert room.cancel_it(chat).id != card.id


# --- The buttons ----------------------------------------------------------------------------


def test_the_customer_cancels_without_a_model(room: Prepared) -> None:
    complaint_id = room.play.at(C.ASSIGNED)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    room.responder = cast("Any", None)  # Nobody could answer now.

    done = room.confirm(chat, card)

    assert (done.state, done.effect, done.buttons) == (S.DONE, E.CANCELLED, ())
    row = room.intake.row(complaint_id)
    assert (row.status, row.cancel_reason_text) == (C.CANCELLED, REASON)
    assert row.cancelled_by_user_id == room.customer.user_id
    assert room.play.still_open(complaint_id) == []
    assert "ComplaintCancelled" in room.intake.events(complaint_id)
    (audit,) = room.intake.audit(card.id)
    assert (audit.action, audit.actor_id, audit.source) == (
        "prepared_action.confirmed",
        room.customer.user_id,
        "api",
    )
    assert REASON not in json.dumps(audit.changes)
    assert room.saved(card).closed_at is not None


@pytest.mark.parametrize("status", [C.IN_PROGRESS, C.AWAITING_COMPLETION_DETAILS])
def test_when_work_has_started_our_team_is_asked(room: Prepared, status: C) -> None:
    complaint_id = room.play.at(status)
    chat = room.chat(complaint_id)
    told = room.use(chat, "cancel_complaint", reason=REASON)
    assert told["button_that_the_customer_must_press"] == "Ask to cancel"
    (card,) = room.cards(chat)
    assert card.effect is E.CANCELLATION_REQUESTED

    assert room.confirm(chat, card).effect is E.CANCELLATION_REQUESTED
    assert room.play.complaint_status(complaint_id) is status
    again = room.use(chat, "cancel_complaint", reason="Please!")
    assert again["error"] == "CANCELLATION_ALREADY_REQUESTED"


def test_open_it_again(room: Prepared) -> None:
    complaint_id = room.play.at(C.COMPLETED)
    chat = room.chat(complaint_id)
    assert room.use(chat, "reopen_complaint", reason="Phir se leak ho raha hai.")["done"] is False
    (card,) = room.cards(chat)
    assert (card.kind, card.effect) == (ActionKind.REOPEN_COMPLAINT, E.REOPENED)

    assert room.confirm(chat, card).state is S.DONE
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW
    review = room.intake.review(complaint_id)
    assert (review.kind, review.reason) == ("reopen", "Phir se leak ho raha hai.")


def test_an_answer_to_a_question(room: Prepared) -> None:
    complaint_id, request_id = room.intake.asked()
    chat = room.chat(complaint_id)
    assert room.use(chat, "submit_requested_information")["error"] == "MISSING_FIELDS"
    assert room.use(chat, "submit_requested_information", answer="Kamra 204")["done"] is False
    (card,) = room.cards(chat)
    assert (card.question, card.effect) == ("Which room?", E.ANSWERED)
    assert [(line.label, line.value) for line in card.lines] == [("Your answer", "Kamra 204")]

    room.confirm(chat, card)
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW
    with room.session_factory() as session:
        saved = session.scalars(
            select(InformationResponse).where(
                InformationResponse.information_request_id == request_id
            )
        ).one()
    assert saved.answers == {"details": "Kamra 204"}
    assert saved.submitted_via is SubmittedVia.CHAT_TOOL
    assert saved.submitted_by_user_id == room.customer.user_id


@pytest.mark.parametrize(
    ("arguments", "effect", "status"),
    [
        ({"fixed": True}, E.COMPLETED, C.COMPLETED),
        ({"fixed": False, "answer": "Ab bhi leak"}, E.REOPENED, C.PENDING_ADMIN_REVIEW),
    ],
)
def test_is_it_fixed(
    room: Prepared, arguments: dict[str, object], effect: ActionEffect, status: C
) -> None:
    complaint_id = room.play.at(C.AWAITING_CUSTOMER_CONFIRMATION)
    chat = room.chat(complaint_id)
    for unclear in ({}, {"answer": "Hm."}, {"fixed": False}):
        told = room.use(chat, "submit_requested_information", **unclear)
        assert told["error"] == "MISSING_FIELDS", unclear
    assert room.use(chat, "submit_requested_information", **arguments)["done"] is False
    (card,) = room.cards(chat)
    assert card.effect is effect
    assert room.play.complaint_status(complaint_id) is C.AWAITING_CUSTOMER_CONFIRMATION

    assert room.confirm(chat, card).effect is effect
    assert room.play.complaint_status(complaint_id) is status


def test_opening_it_again_is_also_the_answer_that_it_is_not_fixed(room: Prepared) -> None:
    complaint_id = room.play.at(C.AWAITING_CUSTOMER_CONFIRMATION)
    chat = room.chat(complaint_id)
    room.use(chat, "reopen_complaint", reason="Still leaks.")
    room.confirm(chat, room.cards(chat)[-1])
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW


def test_the_customer_says_no(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    counts = room.intake.counts()

    for _ in range(2):  # Twice is no error.
        refused = room.refuse(chat, card)
        assert (refused.state, refused.effect, refused.buttons) == (S.REFUSED, None, ())
    with pytest.raises(PreparedActionNotOpenError):
        room.confirm(chat, card)
    counts["IdempotencyRecord"] += 2
    assert room.intake.counts() == counts
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW


# --- Two clicks, and what happened in between ------------------------------------------------


def test_two_clicks_have_one_effect(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    first = room.confirm(chat, card, key="same-key")
    assert room.confirm(chat, card, key="same-key").state is S.DONE
    # Another tab, which still shows the old version.
    assert room.confirm(chat, card).closed_at == first.closed_at
    assert room.intake.events(complaint_id).count("ComplaintCancelled") == 1
    with pytest.raises(PreparedActionNotOpenError):
        room.refuse(chat, card)


def test_many_tabs_at_the_same_moment(room: Prepared) -> None:
    for _ in range(3):
        complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
        chat = room.chat(complaint_id)
        card = room.cancel_it(chat)
        results = together(
            *[partial(room.confirm, chat, card) for _ in range(3)], partial(room.refuse, chat, card)
        )
        states = {one.state for one in results if isinstance(one, ActionView)}
        # Either everybody who said yes, or the one who said no.
        assert len(states) == 1, results
        is_done = states == {S.DONE}
        assert (room.play.complaint_status(complaint_id) is C.CANCELLED) is is_done
        assert room.intake.events(complaint_id).count("ComplaintCancelled") == int(is_done)


def test_the_click_belongs_to_what_the_person_has_seen(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    room.intake.decide(ApproveComplaint, complaint_id)

    with pytest.raises(StaleVersionError):
        room.confirm(chat, card)
    (shown,) = room.cards(chat)
    assert (shown.state, shown.buttons) == (S.OPEN, BOTH)
    assert (shown.version or 0) > (card.version or 0)
    assert room.confirm(chat, shown).state is S.DONE


def test_an_old_card_never_cancels_but_it_can_ask(room: Prepared) -> None:
    """The same as on the page (ADR 0006): work started while the customer was reading."""
    complaint_id = room.play.at(C.ASSIGNED)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    assert card.effect is E.CANCELLED
    room.play.start(complaint_id)
    assert room.cards(chat)[-1].effect is E.CANCELLATION_REQUESTED

    assert room.confirm(chat, card).effect is E.CANCELLATION_REQUESTED
    assert room.play.complaint_status(complaint_id) is C.IN_PROGRESS


def test_who_used_the_page_instead_has_no_buttons_any_more(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    room.play.cancel(complaint_id)

    (shown,) = room.cards(chat)
    assert (shown.state, shown.end_reason, shown.effect, shown.buttons) == (
        S.ENDED,
        EndReason.NOT_POSSIBLE,
        None,
        (),
    )
    # A tab that still shows the buttons: the card then says that it did not work.
    failed = room.confirm(chat, card)
    assert (failed.state, failed.error_code) == (S.FAILED, "COMPLAINT_STATE_CONFLICT")
    assert room.intake.events(complaint_id).count("ComplaintCancelled") == 1
    assert room.saved(card).status is ActionStatus.FAILED


def test_a_question_that_a_colleague_has_answered(room: Prepared) -> None:
    complaint_id, request_id = room.intake.asked()
    chat = room.chat(complaint_id)
    room.use(chat, "submit_requested_information", answer="Room 1")
    (card,) = room.cards(chat)
    room.intake.answer(request_id)

    (shown,) = room.cards(chat)
    assert (shown.state, shown.end_reason) == (S.ENDED, EndReason.NOT_POSSIBLE)
    failed = room.confirm(chat, card, version=shown.version)
    assert failed.error_code == "INFORMATION_REQUEST_NOT_OPEN"


def test_a_fault_of_ours_leaves_the_card_open(
    room: Prepared, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Everything in one transaction: not cancelled, and the card does not say so either."""
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    counts = room.intake.counts()

    def broken(*_: Any, **__: Any) -> UUID:
        raise RuntimeError("the power went out")

    with monkeypatch.context() as patch:
        patch.setattr(SqlOutbox, "add", broken)
        with pytest.raises(RuntimeError, match="power"):
            room.confirm(chat, card, key="again")
    assert room.intake.counts() == counts
    assert room.cards(chat)[0].state is S.OPEN
    assert room.confirm(chat, card, key="again").state is S.DONE


def test_clicks_and_other_changes_never_wait_for_each_other(room: Prepared) -> None:
    """An admin decides, the assistant prepares the next card, and the customer clicks."""
    for _ in range(4):
        complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
        chat = room.chat(complaint_id)
        card = room.cancel_it(chat)
        run = room.send(chat, actor=room.customer)
        start = threading.Barrier(3)

        def at_once(act: Callable[[], Any], start: threading.Barrier = start) -> Any:
            start.wait()
            return act()

        results = together(
            partial(at_once, partial(room.confirm, chat, card)),
            partial(
                at_once, partial(room.intake.decide, RequestComplaintChanges, complaint_id, "Why?")
            ),
            partial(
                at_once,
                partial(
                    PrepareCancellation(room.uow).execute,
                    room.customer,
                    Place(conversation_id=chat, run_id=run.run_id),
                    complaint_id,
                    reason="Another reason",
                ),
            ),
        )
        # Whoever is late gets a clear answer. Nothing hangs, and nothing is a fault of ours.
        assert all(not isinstance(one, RuntimeError) for one in results)
        room.line.launched.clear()


# --- Whose card it is -----------------------------------------------------------------------


def test_nobody_else_presses_the_buttons(room: Prepared, org_b: World) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    colleague_id = invite(room.session_factory, room.chats.world, Role.CUSTOMER).user_id
    colleague = room.chats.world.person(Role.CUSTOMER, user_id=colleague_id)
    for other in (colleague, room.admin, org_b.person(Role.CUSTOMER)):
        for press in (room.confirm, room.refuse):
            with pytest.raises(NotFoundError):
                press(chat, card, actor=other)
    # Under the address of another chat of the same person it does not exist either.
    with pytest.raises(NotFoundError):
        room.confirm(room.chat(), card)
    assert room.cards(chat)[0].state is S.OPEN


def test_who_has_lost_the_right_changes_nothing(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat, general = room.chat(complaint_id), room.chat()
    card = room.cancel_it(chat)
    reference = room.intake.row(complaint_id).reference
    room.use(general, "cancel_complaint", reference=reference, reason=REASON)
    (elsewhere,) = room.cards(general)

    gone = replace(room.customer, account_ids=frozenset({uuid4()}))
    with pytest.raises(NotFoundError):
        room.confirm(chat, card, actor=gone)
    # A chat that belongs to no account stays, but the card shows nothing of the complaint.
    with room.session_factory.begin() as session:
        session.get_one(Conversation, general).customer_account_id = None
    history = ListMessages(room.uow).execute(gone, general, limit=100)
    assert [view.action for view in history.cards.values()] == [None]
    with pytest.raises(NotFoundError):
        room.confirm(general, elsewhere, actor=gone)

    no_role = replace(room.customer, roles=frozenset(), permissions=frozenset())
    with pytest.raises(PermissionDeniedError):
        room.confirm(chat, card, actor=no_role)
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW


def test_an_admin_who_is_also_a_customer_acts_only_as_a_customer(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    both = replace(
        room.customer,
        roles=frozenset({Role.CUSTOMER, Role.ADMIN}),
        permissions=room.customer.permissions | room.admin.permissions,
    )
    assert room.confirm(chat, card, actor=both).state is S.DONE
    assert room.intake.row(complaint_id).cancel_reason_code == "customer_request"


# --- What the assistant knows afterwards ----------------------------------------------------


def test_the_assistant_learns_what_became_of_its_cards(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    assert room.facts(chat) == []
    card = room.cancel_it(chat)
    (waits,) = room.facts(chat)
    assert waits["card"] == card.title
    assert "Nothing has changed yet" in waits["result"]
    # What somebody writes about it changes nothing.
    assert "Nothing has changed yet" in room.facts(chat)[0]["result"]

    room.refuse(chat, card)
    assert "said no" in room.facts(chat)[0]["result"]
    room.confirm(chat, room.cancel_it(chat))
    assert [one["result"].split(".")[0] for one in room.facts(chat)] == [
        "The customer said no on the card",
        "The customer confirmed it, and the complaint was cancelled",
    ]


# --- Notes ----------------------------------------------------------------------------------


def test_a_note_has_the_words_of_the_customer(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    said = "Yeh bhi likh dein: Paani ab   darwazay tak\npohanch gaya hai, it\u2019s bad!"

    told = room.use_note(
        chat, said, "\u201cpaani ab darwazay tak pohanch gaya hai, it's bad!\u201d"
    )

    exact = "Paani ab   darwazay tak\npohanch gaya hai, it\u2019s bad!"
    assert told == {"done": True, "saved": exact, "result": "Our team can read it now."}
    assert room.notes(complaint_id) == [exact]
    assert room.cards(chat) == []
    assert room.tools(room.last) == [("add_complaint_note", {}, ToolStatus.SUCCEEDED, None)]


def test_the_words_can_be_in_an_earlier_message(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    room.ask(chat, ["Should I add that?"], text="It drips more at night.")
    told = room.use_note(chat, "haan", "It drips more at night.")
    assert told["saved"] == "It drips more at night."


@pytest.mark.parametrize(
    "text",
    [
        "The pump is on fire.",
        "It leaks more at night",
        "Should I add that the customer pays double?",
        '"" \u2026',
    ],
)
def test_a_model_cannot_write_a_note_itself(room: Prepared, text: str) -> None:
    """Not what it made up, not a translation, and not what it has said itself."""
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    AddComplaintNote(room.uow).execute(
        room.customer, complaint_id, "The pump is on fire.", idempotency_key=uuid4().hex
    )
    chat = room.chat(complaint_id)
    room.ask(chat, ["Should I add that the customer pays double?"], text="Raat ko zyada leak.")
    assert room.use_note(chat, "haan", text)["error"] == "VALIDATION_FAILED"
    assert room.notes(complaint_id) == ["The pump is on fire."]


def test_a_note_is_never_saved_twice(room: Prepared) -> None:
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    said = "Please add: it is louder now. And the room is 204."
    assert room.use_note(chat, said, "it is louder now.")["saved"] == "it is louder now."
    # Trying again, another part of the same message, and the same words in a new message.
    for message, text in (
        ("Thanks", "it is louder now."),
        ("Thanks", "the room is 204."),
        ("Did you add: It is louder   now.", "It is louder now."),
    ):
        told = room.use_note(chat, message, text)
        assert "no second note" in told["result"], text
    assert room.notes(complaint_id) == ["it is louder now."]


def test_no_note_for_a_finished_complaint(room: Prepared) -> None:
    complaint_id = room.play.at(C.REJECTED)
    chat = room.chat(complaint_id)
    assert room.use_note(chat, "It hums.", "It hums.")["error"] == "COMPLAINT_STATE_CONFLICT"
    assert room.notes(complaint_id) == []


# --- Over HTTP ------------------------------------------------------------------------------


def test_the_buttons_over_http(room: Prepared, signed_in_app: FastAPI) -> None:
    http = Http(signed_in_app, room.chats.world)
    complaint_id = room.play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    old = room.cancel_it(chat)
    room.refuse(chat, old)
    card = room.cancel_it(chat)

    messages = http(Role.CUSTOMER, f"/conversations/{chat}/messages").json()["items"]
    shown = [one["card"] for one in messages if one["type"] == "card"]
    assert [one["action"]["state"] for one in shown] == ["refused", "open"]
    assert shown[1]["entity"] == {"type": "prepared_action", "id": str(card.id)}
    action = shown[1]["action"]
    assert action["allowed_actions"] == ["confirm", "refuse"]
    assert action["lines"] == [{"key": "reason", "label": "Reason", "value": REASON}]

    address = f"/conversations/{chat}/actions/{card.id}"
    without = http(Role.CUSTOMER, f"{address}/confirm", {})
    assert without.status_code == 422
    forged = http(
        Role.CUSTOMER,
        f"{address}/confirm",
        {"expected_version": action["version"], "reason": "Something else"},
    )
    assert forged.status_code == 400
    stale = http(Role.CUSTOMER, f"{address}/confirm", {"expected_version": 99})
    assert error_code(stale) == (409, "STALE_VERSION")
    done = http(Role.CUSTOMER, f"{address}/confirm", {"expected_version": action["version"]})
    assert done.status_code == 200, done.text
    assert (done.json()["state"], done.json()["effect"]) == ("done", "cancelled")
    late = http(Role.CUSTOMER, f"{address}/refuse", method="POST")
    assert error_code(late) == (409, "PREPARED_ACTION_NOT_OPEN")
    assert http(Role.ADMIN, f"{address}/refuse", method="POST").status_code == 404
    assert room.play.complaint_status(complaint_id) is C.CANCELLED


def test_there_is_never_more_than_one_open_card(room: Prepared) -> None:
    chat = room.chat(room.play.at(C.PENDING_ADMIN_REVIEW))
    for number in range(3):
        room.cancel_it(chat, f"Reason {number}")
    with room.session_factory() as session:
        waiting = session.scalar(
            select(func.count())
            .select_from(PreparedAction)
            .where(
                PreparedAction.conversation_id == chat, PreparedAction.status == ActionStatus.OPEN
            )
        )
    assert waiting == 1
