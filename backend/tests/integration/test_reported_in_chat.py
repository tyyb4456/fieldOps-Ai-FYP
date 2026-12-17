"""A new problem that the customer reports in the chat (Doc 12, Phase 6, Part D; ADR 0010)."""

import json
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.application.complaints.create import CreatedComplaint
from app.application.context import ActorContext
from app.application.conversations.actions import ActionView, Click, Place
from app.application.conversations.actions import Prepared as PreparedCard
from app.application.conversations.prepare_report import PrepareReport, SimilarFirst, WantedReport
from app.application.reviews.complaint_decisions import ApproveComplaint
from app.common.exceptions import (
    AppError,
    ConflictError,
    InvalidInputError,
    NotFoundError,
    PossibleDuplicateError,
    PreparedActionNotOpenError,
)
from app.domain.assets.enums import AssetStatus
from app.domain.complaints.enums import ClosedBy, ComplaintStatus, RelationKind, Severity
from app.domain.conversations.actions import (
    ActionButton,
    ActionEffect,
    ActionState,
    ActionStatus,
    EndReason,
)
from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    MessageType,
    ToolStatus,
)
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import Asset, Complaint, CustomerAccount, PreparedAction
from app.infrastructure.outbox.writer import SqlOutbox
from tests.integration.signin import error_code
from tests.integration.test_agent_runs import stranger
from tests.integration.test_closing import Closing
from tests.integration.test_endpoints import _second_customer
from tests.integration.test_intake import Http, make_intake, together
from tests.integration.test_prepared_actions import Prepared
from tests.integration.world import World

pytestmark = pytest.mark.integration
S = ActionState
WRONG = "Mera pump kal raat se  band hai"
SAID = f"Salam! {WRONG},\nscreen par E42 aa raha hai. Jaldi karein."


class Reports(Prepared):
    """The customer reports problems in chats that are about nothing yet."""

    def new_chat(self, **values: Any) -> UUID:
        opened = self.chats.open(self.customer, ConversationScope.COMPLAINT, **values)
        chat: UUID = opened.conversation.id
        return chat

    def tell(self, chat: UUID, said: str = SAID, **arguments: object) -> Any:
        """What the model is told after it used ``create_complaint``."""
        if not {"asset_id", "not_in_the_list"} & arguments.keys():
            arguments["asset_id"] = str(self.intake.asset_id)
        arguments.setdefault("description", said)
        return self.say(chat, said, "create_complaint", **arguments)

    def card(self, chat: UUID, said: str = SAID, **arguments: object) -> ActionView:
        told = self.tell(chat, said, **arguments)
        assert told.get("button_that_the_customer_must_press"), told
        return self.cards(chat)[-1]

    def send_it(self, chat: UUID, card: ActionView, **options: Any) -> ActionView:
        """The click, with what the card shows."""
        seen = options.pop("seen", [one.complaint_id for one in card.similar])
        click = Click(
            seen_similar=frozenset(seen), customer_account_id=options.pop("account", None)
        )
        return self.confirm(chat, card, click=click, **options)

    def reported_in(self, chat: UUID) -> list[Complaint]:
        with self.session_factory() as session:
            return list(session.scalars(select(Complaint).where(Complaint.conversation_id == chat)))

    def references(self) -> list[str]:
        """Of all complaints about the equipment."""
        wanted = select(Complaint.reference).where(Complaint.asset_id == self.intake.asset_id)
        with self.session_factory() as session:
            return list(session.scalars(wanted))

    def said_in(self, chat: UUID) -> UUID:
        """The newest message of the customer."""
        mine = [one for one in self.history(chat, self.customer) if one.type is MessageType.USER]
        newest: UUID = mine[-1].id
        return newest

    def prepare(self, chat: UUID, run_id: UUID, text: str = SAID) -> PreparedCard | SimilarFirst:
        """Without a model."""
        return PrepareReport(self.uow).execute(
            self.customer,
            Place(conversation_id=chat, run_id=run_id),
            self.said_in(chat),
            WantedReport(
                description=[text],
                asset_id=self.intake.asset_id,
                different_from=frozenset(self.references()),
            ),
        )

    def retire(self, asset_id: UUID) -> None:
        with self.session_factory.begin() as session:
            session.get_one(Asset, asset_id).status = AssetStatus.RETIRED

    def other_account(self) -> UUID:
        """A second account, of which this customer is a member too."""
        _, account = _second_customer(self.session_factory, self.chats.world)
        self.customer = replace(self.customer, account_ids=self.customer.account_ids | {account})
        return account


@pytest.fixture
def room(session_factory: Any, org_a: World) -> Reports:
    return Reports(Closing(make_intake(session_factory, org_a)))


def lines(card: ActionView) -> dict[str, object]:
    return {line.key: line.value for line in card.lines}


# --- The card -------------------------------------------------------------------------------


def test_a_report_is_only_a_card_at_first(room: Reports) -> None:
    chat = room.new_chat()
    told = room.tell(
        chat,
        description=["mera PUMP kal raat se band hai"],
        since_when="kal raat se",
        error_code="E42",
        how_bad="not working",
    )
    assert told == {
        "done": False,
        "result": told["result"],
        "button_that_the_customer_must_press": "Send report",
        "what_happens_only_then": "The problem is reported, and the card shows its reference.",
    }
    (card,) = room.cards(chat)
    assert (card.title, card.state, card.effect) == (
        "Report this problem?",
        S.OPEN,
        ActionEffect.CREATED,
    )
    assert card.buttons == (ActionButton.CONFIRM, ActionButton.REFUSE)
    assert (card.complaint_id, card.complaint_reference, card.version) == (None, None, None)
    assert (list(card.similar), card.asks_for_whom) == ([], False)
    found = lines(card)
    assert str(found.pop("equipment")).startswith("Pump")
    assert found == {
        # As the customer wrote it, and not as the model did.
        "description": WRONG,
        "since_when": "kal raat se",
        "error_code": "E42",
        "severity": "not_working",
    }
    assert room.reported_in(chat) == []
    assert room.references() == []
    # What somebody has written is not kept with the tools.
    ((name, saved, status, _),) = room.tools(room.last)
    assert (name, status) == ("create_complaint", ToolStatus.SUCCEEDED)
    for private in ("band", "E42", "kal raat"):
        assert private not in json.dumps(saved)


def test_the_click_reports_it_and_the_chat_is_about_it(room: Reports) -> None:
    chat = room.new_chat()
    card = room.card(chat, error_code="E42", how_bad="not_working", where="screen")

    done = room.send_it(chat, card)

    (complaint,) = room.reported_in(chat)
    assert (done.state, done.effect, done.complaint_id, done.complaint_reference) == (
        S.DONE,
        ActionEffect.CREATED,
        complaint.id,
        complaint.reference,
    )
    assert done.complaint_status is ComplaintStatus.PENDING_ADMIN_REVIEW
    assert (done.title, done.buttons) == ("Report this problem?", ())
    assert (complaint.description, complaint.severity) == (SAID, Severity.NOT_WORKING)
    assert complaint.symptoms == {"error_code": "E42", "where": "screen"}
    assert (complaint.asset_id, complaint.created_by_user_id) == (
        room.intake.asset_id,
        room.customer.user_id,
    )
    # The same as from the form.
    by_form = room.intake.create(confirm_not_duplicate=True).complaint_id
    assert room.intake.events(complaint.id) == room.intake.events(by_form)
    assert "ComplaintCreated" in room.intake.events(complaint.id)
    assert room.intake.history(complaint.id) == room.intake.history(by_form)
    assert [one.action for one in room.intake.audit(complaint.id)] == ["complaint.created"]
    (pressed,) = room.intake.audit(card.id)
    assert pressed.action == "prepared_action.confirmed"
    assert (pressed.changes or {})["complaint_id"] == str(complaint.id)

    row = room.chats.row(chat)
    assert (row.linked_complaint_id, row.customer_account_id) == (
        complaint.id,
        complaint.customer_account_id,
    )
    assert (row.scope, row.purpose) == (ConversationScope.COMPLAINT, ConversationPurpose.INTAKE)
    assert room.chats.get(room.customer, chat).title == f"Complaint {complaint.reference}"
    # "Chat about this complaint" on its page opens this chat.
    assert room.chat(complaint.id) == chat


def test_the_next_answer_knows_the_complaint(room: Reports) -> None:
    chat = room.new_chat()
    room.send_it(chat, room.card(chat))
    (complaint,) = room.reported_in(chat)
    (fact,) = room.facts(chat)
    assert complaint.reference in fact["result"]
    look = [one for one in room.model.heard[0] if isinstance(one, AIMessage) and one.tool_calls]
    assert [one["name"] for one in look[0].tool_calls] == ["get_complaint_details"]
    details = next(one for one in room.model.heard[0] if isinstance(one, ToolMessage))
    assert json.loads(details.text)["reference"] == complaint.reference


def test_a_decision_afterwards_arrives_in_the_chat(room: Reports) -> None:
    chat = room.new_chat()
    room.send_it(chat, room.card(chat))
    before = len(room.history(chat, room.customer))
    (complaint,) = room.reported_in(chat)
    room.intake.decide(ApproveComplaint, complaint.id)
    assert len(room.history(chat, room.customer)) == before + 1


# --- Only the words of the customer ---------------------------------------------------------


@pytest.mark.parametrize(
    "written",
    [
        "The pump has been off since last night",  # A translation.
        "Mera pump kal raat se kharab hai",  # One word is another one.
        "era pump kal raat",  # It begins in the middle of a word.
        "Mera pump kal ra",
        "Which pump is it?",  # The assistant has said this.
    ],
)
def test_a_model_cannot_write_the_report(room: Reports, written: str) -> None:
    chat = room.new_chat()
    room.ask(chat, ["Which pump is it?"], text="Salam")
    for place in ("description", "since_when", "where", "error_code"):
        told = room.tell(chat, **{place: written})
        assert told["error"] == "VALIDATION_FAILED", place
        assert "copied exactly" in told["message"]
    assert room.cards(chat) == []


def test_parts_of_several_messages_in_the_order_of_the_customer(room: Reports) -> None:
    chat = room.new_chat()
    room.ask(chat, ["Which one?"], text="Pump shor karta hai. Please help!")
    card = room.card(
        chat,
        "Basement wala. Paani bhi nikalta hai.",
        # In another order, and one part twice.
        description=["Paani bhi nikalta hai.", "Pump shor karta hai.", "bhi nikalta"],
        where="Basement wala",
    )
    assert lines(card)["description"] == "Pump shor karta hai.\nPaani bhi nikalta hai."


# --- Which equipment ------------------------------------------------------------------------


def test_the_equipment_must_be_clear(room: Reports) -> None:
    chat = room.new_chat()
    assert room.say(chat, SAID, "create_complaint", description=SAID)["error"] == "MISSING_FIELDS"
    both = room.tell(chat, asset_id=str(room.intake.asset_id), not_in_the_list=True)
    assert both["error"] == "VALIDATION_FAILED"
    assert room.cards(chat) == []

    assert lines(room.card(chat, not_in_the_list=True))["equipment"] == "Not on your list"
    # It was opened from the page of the equipment.
    known = room.new_chat(asset_id=room.intake.asset_id)
    assert room.say(known, SAID, "create_complaint", description=SAID)["done"] is False
    assert room.saved(room.cards(known)[0]).asset_id == room.intake.asset_id


def test_equipment_that_was_switched_off_meanwhile(room: Reports) -> None:
    chat = room.new_chat()
    card = room.card(chat)
    room.retire(room.intake.asset_id)

    (shown,) = room.cards(chat)
    assert (shown.state, shown.end_reason, shown.buttons) == (S.ENDED, EndReason.NOT_POSSIBLE, ())
    # A tab that still shows the buttons.
    failed = room.send_it(chat, card)
    assert (failed.state, failed.error_code) == (S.FAILED, "VALIDATION_FAILED")
    assert room.reported_in(chat) == []
    assert room.tell(chat)["error"] == "VALIDATION_FAILED"


def test_a_report_stays_readable_when_its_equipment_is_gone(room: Reports) -> None:
    chat = room.new_chat()
    room.send_it(chat, room.card(chat))
    room.retire(room.intake.asset_id)
    (shown,) = room.cards(chat)
    assert (shown.state, shown.effect) == (S.DONE, ActionEffect.CREATED)
    assert str(lines(shown)["equipment"]).startswith("Pump")


# --- For which account ----------------------------------------------------------------------


def test_only_the_customer_chooses_between_accounts(room: Reports) -> None:
    own = room.chats.world.ids[CustomerAccount]
    other = room.other_account()
    chat = room.new_chat()
    told = room.tell(chat, not_in_the_list=True)
    assert "chooses for which account" in told["also_on_the_card"]
    (card,) = room.cards(chat)
    assert card.asks_for_whom

    with pytest.raises(InvalidInputError, match="who this is for"):
        room.send_it(chat, card)
    with pytest.raises(NotFoundError):
        room.send_it(chat, card, account=uuid4())
    assert room.cards(chat)[0].state is S.OPEN

    room.send_it(chat, card, account=other)
    (complaint,) = room.reported_in(chat)
    assert complaint.customer_account_id == other
    assert room.chats.row(chat).customer_account_id == other
    # Who leaves that account does not see the chat any more.
    room.customer = replace(room.customer, account_ids=frozenset({own}))
    with pytest.raises(NotFoundError):
        room.cards(chat)


def test_the_account_of_the_equipment_is_known(room: Reports) -> None:
    own = room.chats.world.ids[CustomerAccount]
    room.other_account()
    chat = room.new_chat()
    card = room.card(chat)
    assert not card.asks_for_whom
    assert lines(card)["account"] == "Acme"
    with pytest.raises(InvalidInputError, match="known already"):
        room.send_it(chat, card, account=own)
    room.send_it(chat, card)
    assert room.chats.row(chat).customer_account_id == own


# --- Similar complaints ---------------------------------------------------------------------


def test_similar_complaints_come_first(room: Reports) -> None:
    known = room.intake.create()
    chat = room.new_chat()
    told = room.tell(chat)
    assert (told["done"], [one["reference"] for one in told["similar_complaints"]]) == (
        False,
        [known.reference],
    )
    assert room.cards(chat) == []
    # Another one does not help.
    assert "similar_complaints" in room.tell(chat, different_from=["FO-1"])

    told = room.tell(chat, different_from=[known.reference.lower()])
    assert told["button_that_the_customer_must_press"] == "It's a different problem, send it"
    (card,) = room.cards(chat)
    assert [one.complaint_id for one in card.similar] == [known.complaint_id]
    with pytest.raises(PossibleDuplicateError):
        room.send_it(chat, card, seen=[])
    assert room.cards(chat)[0].state is S.OPEN

    room.send_it(chat, card, seen=[known.complaint_id, uuid4()])
    (complaint,) = room.reported_in(chat)
    (created,) = room.intake.audit(complaint.id)
    changes = created.changes or {}
    assert changes["different_from"] == [str(known.complaint_id)]
    assert changes["confirm_not_duplicate"] is False
    # The card is history now, and asks nothing.
    assert list(room.cards(chat)[0].similar) == []


def test_somebody_used_the_form_meanwhile(room: Reports) -> None:
    chat = room.new_chat()
    card = room.card(chat)
    late = room.intake.create().complaint_id

    counts = room.intake.counts()
    with pytest.raises(PossibleDuplicateError):
        room.send_it(chat, card)
    assert room.intake.counts() == counts
    (shown,) = room.cards(chat)
    assert (shown.state, [one.complaint_id for one in shown.similar]) == (S.OPEN, [late])
    assert room.send_it(chat, shown).state is S.DONE


def test_it_goes_on_with_a_completed_complaint(room: Reports) -> None:
    earlier = room.intake.create()
    chat = room.new_chat()
    too_early = room.tell(chat, follow_up_of=earlier.reference, different_from=[earlier.reference])
    assert too_early["error"] == "COMPLAINT_STATE_CONFLICT"
    room.intake.set(
        earlier.complaint_id,
        status=ComplaintStatus.COMPLETED,
        closed_by=ClosedBy.CUSTOMER,
        completed_at=datetime.now(UTC),
    )
    assert "reopen_complaint" in room.tell(chat, follow_up_of=earlier.reference)["message"]

    room.intake.set(earlier.complaint_id, completed_at=datetime.now(UTC) - timedelta(days=30))
    card = room.card(chat, follow_up_of=earlier.reference)
    assert lines(card)["follow_up_of"] == earlier.reference
    assert list(card.similar) == []
    room.send_it(chat, card)
    (complaint,) = room.reported_in(chat)
    assert (complaint.related_complaint_id, complaint.relation_kind) == (
        earlier.complaint_id,
        RelationKind.FOLLOW_UP,
    )


# --- One chat, one complaint ----------------------------------------------------------------


def test_a_second_problem_needs_another_chat(room: Reports) -> None:
    chat = room.new_chat()
    room.send_it(chat, room.card(chat))
    (complaint,) = room.reported_in(chat)
    told = room.tell(chat, "Aur fan bhi kharab hai.", not_in_the_list=True)
    assert told["error"] == "VALIDATION_FAILED"
    assert complaint.reference in told["message"]
    assert len(room.reported_in(chat)) == 1
    other = room.new_chat()
    assert room.send_it(other, room.card(other, not_in_the_list=True)).state is S.DONE

    with room.uow(room.customer) as uow:
        uow.conversations.lock(chat)
        with pytest.raises(ConflictError):
            uow.conversations.link(chat, complaint.id, complaint.customer_account_id)


def test_a_new_card_takes_the_place_of_the_old_one(room: Reports) -> None:
    chat = room.new_chat()
    old = room.card(chat)
    assert room.tell(chat)["result"].startswith("The same card")
    room.card(chat, "Nahi, fan kharab hai.", not_in_the_list=True)
    assert [one.state for one in room.cards(chat)] == [S.ENDED, S.OPEN]
    with pytest.raises(PreparedActionNotOpenError):
        room.send_it(chat, old)
    assert room.reported_in(chat) == []


def test_the_customer_says_no_or_nothing(room: Reports) -> None:
    chat = room.new_chat()
    assert room.refuse(chat, room.card(chat)).state is S.REFUSED
    late = room.card(chat)
    room.change(late, expires_at=datetime.now(UTC) - timedelta(minutes=1))
    assert room.cards(chat)[-1].end_reason is EndReason.EXPIRED
    with pytest.raises(PreparedActionNotOpenError):
        room.send_it(chat, late)
    assert room.reported_in(chat) == []
    assert room.chats.row(chat).linked_complaint_id is None


# --- Two clicks, and what goes wrong --------------------------------------------------------


def test_two_clicks_create_one_complaint(room: Reports) -> None:
    chat = room.new_chat()
    card = room.card(chat)
    first = room.send_it(chat, card, key="same-key")
    assert room.send_it(chat, card, key="same-key").complaint_id == first.complaint_id
    assert room.send_it(chat, card).complaint_id == first.complaint_id
    assert len(room.reported_in(chat)) == 1


def test_many_tabs_at_the_same_moment(room: Reports) -> None:
    for _ in range(4):
        chat = room.new_chat()
        card = room.card(chat, not_in_the_list=True)
        results = together(
            *[partial(room.send_it, chat, card) for _ in range(4)], partial(room.refuse, chat, card)
        )
        states = {one.state for one in results if isinstance(one, ActionView)}
        assert len(states) == 1, results
        assert len(room.reported_in(chat)) == int(states == {S.DONE})


def test_a_fault_of_ours_leaves_nothing_behind(
    room: Reports, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = room.new_chat()
    card = room.card(chat)
    counts = room.intake.counts()

    def broken(*_: Any, **__: Any) -> UUID:
        raise RuntimeError("the power went out")

    with monkeypatch.context() as patch:
        patch.setattr(SqlOutbox, "add", broken)
        with pytest.raises(RuntimeError, match="power"):
            room.send_it(chat, card, key="again")
    assert room.intake.counts() == counts
    assert room.chats.row(chat).linked_complaint_id is None
    assert room.cards(chat)[0].state is S.OPEN
    assert room.send_it(chat, card, key="again").state is S.DONE


def test_an_answer_that_was_stopped_leaves_no_card(room: Reports) -> None:
    chat = room.new_chat()
    run = room.ask(chat, ["Yes."], text=SAID)
    with pytest.raises(ConflictError, match="stopped"):
        room.prepare(chat, run.run_id)
    assert room.cards(chat) == []


def test_clicks_the_form_and_the_next_card_never_wait_for_each_other(room: Reports) -> None:
    """The old card is clicked, the next one is prepared, and a colleague uses the form: all for
    the same equipment, at the same time. A deadlock would be a fault, and not a result."""
    for _ in range(6):
        chat = room.new_chat()
        card = room.card(chat, different_from=room.references())
        run = room.send(chat, SAID, actor=room.customer)
        start = threading.Barrier(3)

        def at_once(act: Callable[[], Any], start: threading.Barrier = start) -> Any:
            start.wait()
            return act()

        results = together(
            partial(at_once, partial(room.send_it, chat, card)),
            partial(at_once, partial(room.prepare, chat, run.run_id, WRONG)),
            partial(at_once, partial(room.intake.create, confirm_not_duplicate=True)),
        )
        known = (AppError, ActionView, PreparedCard, SimilarFirst, CreatedComplaint)
        assert all(isinstance(one, known) for one in results), results
        reported = room.reported_in(chat)
        assert len(reported) <= 1
        if reported:
            # Nothing waits in a chat that has its complaint.
            assert not [one for one in room.cards(chat) if one.state is S.OPEN]
        room.line.launched.clear()


# --- Others ---------------------------------------------------------------------------------


def test_nothing_is_reported_for_others(room: Reports, org_b: World) -> None:
    _, account = _second_customer(room.session_factory, room.chats.world)
    other = stranger(room, account)
    secret = room.intake.create(actor=other, asset_id=None)
    elsewhere = make_intake(room.session_factory, org_b)
    chat = room.new_chat()
    for asset_id in (elsewhere.asset_id, uuid4()):
        assert room.tell(chat, asset_id=str(asset_id))["error"] == "NOT_FOUND"
    assert room.tell(chat, follow_up_of=secret.reference)["error"] == "NOT_FOUND"
    assert room.cards(chat) == []

    card = room.card(chat)
    people: list[ActorContext] = [other, room.admin, room.intake.technician, elsewhere.customer]
    for actor in people:
        with pytest.raises(AppError):
            room.send_it(chat, card, actor=actor)
    assert room.reported_in(chat) == []


def test_who_has_lost_the_equipment_sees_no_card(room: Reports) -> None:
    other = room.other_account()
    chat = room.new_chat()
    card = room.card(chat)
    room.customer = replace(room.customer, account_ids=frozenset({other}))
    assert room.cards(chat) == []
    with pytest.raises(NotFoundError):
        room.send_it(chat, card)
    assert room.reported_in(chat) == []


def test_a_click_must_fit_its_card(room: Reports) -> None:
    chat = room.new_chat()
    card = room.card(chat)
    with pytest.raises(InvalidInputError, match="no version"):
        room.confirm(chat, card, click=Click(expected_version=1))
    about = room.chat(room.play.at(ComplaintStatus.PENDING_ADMIN_REVIEW))
    cancel = room.cancel_it(about)
    for click in (
        Click(),
        Click(expected_version=cancel.version, seen_similar=frozenset({uuid4()})),
        Click(expected_version=cancel.version, customer_account_id=uuid4()),
    ):
        with pytest.raises(InvalidInputError):
            room.confirm(about, cancel, click=click)
    assert room.cards(about)[0].state is S.OPEN


def test_the_database_keeps_the_rules_too(room: Reports) -> None:
    card = room.card(room.new_chat())
    closed = {"status": ActionStatus.DONE, "closed_at": datetime.now(UTC)}
    wrongs: list[dict[str, Any]] = [
        {"complaint_id": room.chats.complaint_id},
        {"kind": "cancel_complaint"},
        {**closed, "result": "created"},
        {**closed, "result": "cancelled", "complaint_id": room.chats.complaint_id},
    ]
    for wrong in wrongs:
        with pytest.raises(IntegrityError), room.session_factory.begin() as session:
            session.execute(
                update(PreparedAction).where(PreparedAction.id == card.id).values(**wrong)
            )


# --- Over HTTP ------------------------------------------------------------------------------


def test_the_report_over_http(room: Reports, signed_in_app: FastAPI) -> None:
    http = Http(signed_in_app, room.chats.world)
    known = room.intake.create()
    chat = room.new_chat()
    room.card(chat, different_from=[known.reference])

    def shown() -> Any:
        messages = http(Role.CUSTOMER, f"/conversations/{chat}/messages").json()["items"]
        return next(one["card"]["action"] for one in messages if one["type"] == "card")

    action = shown()
    assert (action["complaint_id"], action["version"], action["asks_for_account"]) == (
        None,
        None,
        False,
    )
    (similar,) = action["similar_complaints"]
    assert similar["display_reference"] == known.reference

    address = f"/conversations/{chat}/actions/{action['id']}/confirm"
    unseen = http(Role.CUSTOMER, address, {})
    assert error_code(unseen) == (409, "POSSIBLE_DUPLICATE")
    changed = http(Role.CUSTOMER, address, {"description": "Something else"})
    assert changed.status_code == 400
    done = http(Role.CUSTOMER, address, {"seen_similar_complaint_ids": [str(known.complaint_id)]})
    assert done.status_code == 200, done.text
    assert (done.json()["effect"], done.json()["complaint_status"]) == (
        "created",
        "pending_admin_review",
    )
    (complaint,) = room.reported_in(chat)
    assert shown()["complaint_reference"] == complaint.reference
    about = http(Role.CUSTOMER, f"/conversations/{chat}").json()
    assert about["title"] == f"Complaint {complaint.reference}"
