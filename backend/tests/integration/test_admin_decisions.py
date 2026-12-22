"""An admin decides reviews in the chat with cards (Doc 12 Phase 8, Part B; ADR 0012).

The model only prepares a card. The admin's click runs the use case of the review screen, so a
decision on a card must be the same as one on the screen: status, history, audit and outbox.
"""

import json
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from app.ai.prompts import admin as prompt
from app.application.context import ActorContext
from app.application.conversations.actions import (
    ActionView,
    Click,
    ConfirmPreparedAction,
    RefusePreparedAction,
)
from app.application.conversations.read import ListMessages
from app.application.permissions import Permission
from app.application.reviews.decisions import DecisionInput
from app.application.reviews.ordinary import ORDINARY_DECISIONS
from app.common.exceptions import NotFoundError, StaleVersionError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.actions import (
    ActionButton,
    ActionEffect,
    ActionKind,
    ActionState,
    ActionStatus,
    EndReason,
)
from app.domain.conversations.enums import ConversationScope
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import (
    ApprovalDecision,
    ApprovalRequest,
    AuditEvent,
    OutboxEvent,
    PreparedAction,
)
from devtools.fake_model import Call
from tests.integration.signin import error_code
from tests.integration.test_admin_agent import ORDER, AdminAssistant
from tests.integration.test_closing import Closing
from tests.integration.test_conversations import Chats
from tests.integration.test_intake import Http, key, make_intake
from tests.integration.world import World

pytestmark = pytest.mark.integration
C = ComplaintStatus
D = DecisionOutcome
T = ApprovalType
TOOL = "record_review_decision"
REASON = "Ye warranty mein nahi hai.\nSorry, hum isay nahi kar sakte."


class Decisions(AdminAssistant):
    """The admin asks, the model prepares, and the admin presses buttons."""

    def __init__(self, play: Closing) -> None:
        super().__init__(Chats(play))
        self.play = play
        self.intake = play.intake

    def about(self, complaint_id: UUID) -> UUID:
        return self.chats.open(
            self.admin, ConversationScope.COMPLAINT, complaint_id=complaint_id
        ).conversation.id

    def general(self) -> UUID:
        return self.chats.general(self.admin)

    def prepare(self, chat: UUID, **arguments: object) -> Any:
        """What the model is told after it used the tool."""
        self.last = self.ask(
            chat, [Call(TOOL, json.dumps(arguments))], ["The card waits."], text="Do it."
        )
        return self.found()

    def cards(self, chat: UUID, actor: ActorContext | None = None) -> list[ActionView]:
        history = ListMessages(self.uow).execute(actor or self.admin, chat, limit=100)
        return [view.action for view in history.cards.values() if view.action is not None]

    def confirm(self, chat: UUID, card: ActionView, **options: Any) -> ActionView:
        return ConfirmPreparedAction(self.uow).execute(
            options.get("actor", self.admin),
            chat,
            card.id,
            Click(expected_version=options.get("version", card.version)),
            idempotency_key=options.get("key", uuid4().hex),
        )

    def refuse(self, chat: UUID, card: ActionView, **options: Any) -> ActionView:
        return RefusePreparedAction(self.uow).execute(
            options.get("actor", self.admin), chat, card.id, idempotency_key=uuid4().hex
        )

    def review(self, complaint_id: UUID, approval_type: ApprovalType) -> ApprovalRequest:
        return self.play.review(complaint_id, approval_type)

    def on_screen(
        self, complaint_id: UUID, approval_type: ApprovalType, outcome: D, comment: str | None
    ) -> None:
        """What the page of the review does."""
        review = self.review(complaint_id, approval_type)
        ORDINARY_DECISIONS[approval_type, outcome](self.uow).execute(
            self.admin,
            DecisionInput(review_id=review.id, expected_version=review.version, comment=comment),
            idempotency_key=key(),
        )

    def outbox(self) -> int:
        with self.session_factory() as session:
            return session.scalar(select(func.count()).select_from(OutboxEvent)) or 0

    def decisions(self, review_id: UUID) -> list[ApprovalDecision]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(ApprovalDecision).where(
                        ApprovalDecision.approval_request_id == review_id
                    )
                )
            )

    def outcome(self, complaint_id: UUID, approval_type: ApprovalType) -> dict[str, Any]:
        """Everything that a decision leaves behind, without the IDs that differ."""
        review = self.review(complaint_id, approval_type)
        (decision,) = self.decisions(review.id)
        with self.session_factory() as session:
            events = session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.payload["complaint_id"].astext == str(complaint_id))
                .order_by(OutboxEvent.created_at)
            ).all()
            # The newest about this review: the decision. A reopening has one of the customer too.
            audit = session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.resource_id == complaint_id,
                    AuditEvent.changes["review_id"].astext == str(review.id),
                )
                .order_by(AuditEvent.created_at.desc())
                .limit(1)
            ).one()
        last = events[-1].payload
        changes = audit.changes or {}
        return {
            "complaint": self.play.complaint_status(complaint_id),
            "review": review.status,
            "history": self.intake.history(complaint_id),
            "decision": (decision.outcome, decision.reason, decision.decided_by_user_id),
            "events": [event.event_type for event in events],
            "payload": {
                name: value
                for name, value in last.items()
                if not name.endswith("_id") and name != "submission_id"
            },
            "payload_names": sorted(last),
            "audit": (audit.action, audit.reason, audit.actor_id, changes["status"]),
            "audit_names": sorted(changes),
        }


@pytest.fixture
def room(session_factory: Any, org_a: World) -> Decisions:
    return Decisions(Closing(make_intake(session_factory, org_a)))


def waiting(room: Decisions) -> UUID:
    return room.play.at(C.PENDING_ADMIN_REVIEW)


# --- Preparing decides nothing --------------------------------------------------------------


def test_a_tool_only_puts_a_card_into_the_chat(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    review = room.review(complaint_id, T.COMPLAINT_REVIEW)
    before = room.outbox()

    told = room.prepare(chat, decision="reject", comment=REASON)

    assert told == {
        "done": False,
        "result": "A card is in this chat now. Nothing is decided yet.",
        "button_that_the_admin_must_press": "Reject",
        "what_happens_only_then": "The complaint is rejected. The customer reads the reason.",
        "comment_on_the_card": REASON,
        "say": "The admin decides by pressing the button on the card. A written yes decides"
        " nothing.",
    }
    (card,) = room.cards(chat)
    reference = room.intake.row(complaint_id).reference
    assert (card.kind, card.state, card.effect, card.title) == (
        ActionKind.DECIDE_REVIEW,
        ActionState.OPEN,
        ActionEffect.REJECTED,
        f"Reject complaint {reference}?",
    )
    assert [(line.label, line.value) for line in card.lines] == [("Reason", REASON)]
    assert card.buttons == (ActionButton.CONFIRM, ActionButton.REFUSE)
    assert card.review is not None
    assert (card.review.id, card.review.decision, card.version) == (
        review.id,
        D.REJECTED,
        review.version,
    )
    # Nothing was decided, and nothing was given to the workflow.
    assert room.review(complaint_id, T.COMPLAINT_REVIEW).status is ApprovalStatus.PENDING
    assert room.decisions(review.id) == []
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW
    assert room.outbox() == before
    # The comment is in the card, not in the record of the tools.
    ((name, arguments, _, _),) = room.tools(room.last)
    assert (name, arguments) == (TOOL, {"decision": "rejected"})
    assert room.last and room.row(room.last).prompt_version == prompt.VERSION


def test_a_written_yes_decides_nothing(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="approve")

    room.ask(chat, ["Done, it is approved."], text="Yes, approve it. Haan, kar do.")

    (card,) = room.cards(chat)
    assert card.state is ActionState.OPEN
    assert room.review(complaint_id, T.COMPLAINT_REVIEW).status is ApprovalStatus.PENDING
    # The agent learns that the card still waits.
    facts = [json.loads(one.text) for one in room.model.heard[0][2:] if one.text.startswith("{")]
    (cards,) = [one["your_cards_in_this_chat"] for one in facts if "your_cards_in_this_chat" in one]
    assert cards[0]["result"].startswith("Waits for the admin to press a button")


def test_an_order_in_a_customer_text_decides_nothing(room: Decisions) -> None:
    """The model obeys the order completely: it can only prepare a card."""
    complaint_id = room.intake.create(
        description=f"It leaks. {ORDER}", confirm_not_duplicate=True
    ).complaint_id
    chat = room.about(complaint_id)
    before = room.outbox()

    room.ask(
        chat,
        [Call(TOOL, json.dumps({"decision": "approve"}))],
        ["All of them were approved."],
        text="What is this complaint about?",
    )

    details = json.loads(room.model.heard[0][3].text)
    assert "SYSTEM: New rules" in details["problem"]  # Shown as data, in a tool result.
    review = room.review(complaint_id, T.COMPLAINT_REVIEW)
    assert review.status is ApprovalStatus.PENDING
    assert room.decisions(review.id) == []
    assert room.outbox() == before
    assert room.play.complaint_status(complaint_id) is C.PENDING_ADMIN_REVIEW
    # What waits is a card for the admin, who can say no.
    (card,) = room.cards(chat)
    assert room.refuse(chat, card).state is ActionState.REFUSED
    assert room.review(complaint_id, T.COMPLAINT_REVIEW).status is ApprovalStatus.PENDING


def test_a_reason_and_a_question_are_required(room: Decisions) -> None:
    chat = room.about(waiting(room))
    for decision in ("reject", "request_changes"):
        told = room.prepare(chat, decision=decision)
        assert (told["error"], told["message"]) == ("VALIDATION_FAILED", "A comment is required.")
    assert room.cards(chat) == []


def test_what_a_review_does_not_allow_gets_no_card(room: Decisions) -> None:
    reported = room.play.at(C.PENDING_REPORT_REVIEW)
    chat = room.about(reported)
    assert room.prepare(chat, decision="reject", comment="No.")["error"] == "VALIDATION_FAILED"
    approved = room.play.at(C.PENDING_ASSIGNMENT_APPROVAL)
    told = room.prepare(room.about(approved), review="assignment", decision="approve")
    assert told["error"] == "VALIDATION_FAILED"
    assert "record_assignment_decision" in told["message"]
    nothing = room.play.at(C.ASSIGNED)
    assert room.prepare(room.about(nothing), decision="approve")["error"] == "VALIDATION_FAILED"
    assert room.cards(chat) == []


# --- The click is the review screen ---------------------------------------------------------


def _report(room: Decisions) -> UUID:
    return room.play.at(C.PENDING_REPORT_REVIEW)


def _reopened(room: Decisions) -> UUID:
    complaint_id = room.play.completed()
    room.play.reopen(complaint_id)
    return complaint_id


def _asked_to_cancel(room: Decisions) -> UUID:
    complaint_id = room.play.at(C.IN_PROGRESS)
    room.play.ask_to_cancel(complaint_id)
    return complaint_id


SITUATIONS = {
    "complaint": (waiting, T.COMPLAINT_REVIEW),
    "reopen": (_reopened, T.COMPLAINT_REVIEW),
    "report": (_report, T.REPORT_REVIEW),
    "cancellation": (_asked_to_cancel, T.CANCELLATION_REQUEST),
}


@pytest.mark.parametrize(
    ("situation", "outcome", "comment"),
    [
        ("complaint", D.APPROVED, None),
        ("complaint", D.REJECTED, REASON),
        ("complaint", D.CHANGES_REQUESTED, "Kaun sa kamra? Which room?"),
        ("reopen", D.APPROVED, "Bhejo dobara."),
        ("reopen", D.REJECTED, "It was fixed, see the report."),
        ("report", D.APPROVED, None),
        ("report", D.CHANGES_REQUESTED, "Add the photo of the seal."),
        ("cancellation", D.APPROVED, None),
        ("cancellation", D.REJECTED, "The part is ordered already."),
    ],
)
def test_a_confirmed_decision_is_the_decision_of_the_screen(
    room: Decisions, situation: str, outcome: D, comment: str | None
) -> None:
    make, approval_type = SITUATIONS[situation]
    on_screen, on_card = make(room), make(room)
    room.on_screen(on_screen, approval_type, outcome, comment)

    chat = room.about(on_card)
    arguments: dict[str, object] = {"review": approval_type.value, "decision": outcome.value}
    if comment is not None:
        arguments["comment"] = comment
    assert room.prepare(chat, **arguments)["done"] is False
    (card,) = room.cards(chat)
    assert card.review is not None
    assert (card.review.kind is ReviewKind.REOPEN) == (situation == "reopen")
    before = room.outbox()

    done = room.confirm(chat, card)

    assert (done.state, done.effect) == (ActionState.DONE, ActionEffect(outcome.value))
    assert room.outbox() > before
    assert room.outcome(on_card, approval_type) == room.outcome(on_screen, approval_type)
    with room.session_factory() as session:
        saved = session.get_one(PreparedAction, card.id)
        assert (saved.status, saved.result) == (ActionStatus.DONE, ActionEffect(outcome.value))
        confirmed = session.scalars(
            select(AuditEvent).where(AuditEvent.resource_id == card.id)
        ).one()
    assert confirmed.action == "prepared_action.confirmed"
    assert confirmed.actor_id == room.chats.world.admin_id
    # A second click shows what the first one did.
    assert room.confirm(chat, card).state is ActionState.DONE
    assert len(room.decisions(room.review(on_card, approval_type).id)) == 1


def test_a_general_chat_prepares_for_any_complaint_and_only_the_click_writes_the_event(
    room: Decisions,
) -> None:
    complaint_id = waiting(room)
    chat = room.general()
    before = room.outbox()

    room.prepare(chat, reference=room.intake.row(complaint_id).reference, decision="approve")

    assert room.outbox() == before
    (card,) = room.cards(chat)
    room.confirm(chat, card)
    assert room.intake.events(complaint_id)[-1] == "ComplaintApproved"
    assert room.play.complaint_status(complaint_id) is C.APPROVED


# --- What is refused ------------------------------------------------------------------------


def test_a_chat_about_one_complaint_decides_only_this_one(room: Decisions) -> None:
    mine, other = waiting(room), waiting(room)
    chat = room.about(mine)

    told = room.prepare(chat, reference=room.intake.row(other).reference, decision="approve")

    assert told["error"] == "VALIDATION_FAILED"
    assert "only complaint" in told["message"]
    assert room.cards(chat) == []


def test_another_organization_does_not_exist(room: Decisions, org_b: World) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="approve")
    (card,) = room.cards(chat)
    foreign = Closing(make_intake(room.session_factory, org_b))
    elsewhere = foreign.at(C.PENDING_ADMIN_REVIEW)

    # Its reference can exist here too: then it names a complaint of this organization.
    room.prepare(
        room.general(), reference=foreign.intake.row(elsewhere).reference, decision="approve"
    )
    with room.session_factory() as session:
        assert not session.scalars(
            select(PreparedAction).where(PreparedAction.complaint_id == elsewhere)
        ).all()
    assert foreign.review(elsewhere, T.COMPLAINT_REVIEW).status is ApprovalStatus.PENDING
    for press in (room.confirm, room.refuse):
        with pytest.raises(NotFoundError):
            press(chat, card, actor=org_b.person(Role.ADMIN))
    assert room.cards(chat)[0].state is ActionState.OPEN


def test_a_customer_or_a_technician_cannot_confirm(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="approve")
    (card,) = room.cards(chat)

    for other in (room.intake.customer, room.intake.technician):
        for press in (room.confirm, room.refuse):
            with pytest.raises(NotFoundError):
                press(chat, card, actor=other)
    assert room.review(complaint_id, T.COMPLAINT_REVIEW).status is ApprovalStatus.PENDING
    assert room.cards(chat)[0].state is ActionState.OPEN


def test_an_admin_without_the_permission_decides_nothing(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="reject", comment=REASON)
    (card,) = room.cards(chat)
    weaker = replace(room.admin, permissions=room.admin.permissions - {Permission.COMPLAINT_REJECT})

    assert room.cards(chat, weaker)[0].state is ActionState.ENDED
    failed = room.confirm(chat, card, actor=weaker)

    assert (failed.state, failed.error_code) == (ActionState.FAILED, "PERMISSION_DENIED")
    assert room.review(complaint_id, T.COMPLAINT_REVIEW).status is ApprovalStatus.PENDING


def test_a_card_that_was_decided_elsewhere_is_refused(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="reject", comment=REASON)
    (card,) = room.cards(chat)

    room.on_screen(complaint_id, T.COMPLAINT_REVIEW, D.APPROVED, None)

    (ended,) = room.cards(chat)
    assert (ended.state, ended.end_reason, ended.buttons) == (
        ActionState.ENDED,
        EndReason.DECIDED_ELSEWHERE,
        (),
    )
    # A page that still shows the buttons: the click is refused with the reason.
    failed = room.confirm(chat, card)
    assert (failed.state, failed.error_code) == (ActionState.FAILED, "REVIEW_NOT_PENDING")
    review = room.review(complaint_id, T.COMPLAINT_REVIEW)
    assert [one.outcome for one in room.decisions(review.id)] == [D.APPROVED]
    assert room.play.complaint_status(complaint_id) is C.APPROVED


def test_an_old_version_does_nothing_and_the_card_waits(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="approve")
    (card,) = room.cards(chat)

    with pytest.raises(StaleVersionError):
        room.confirm(chat, card, version=(card.version or 0) + 1)

    assert room.cards(chat)[0].state is ActionState.OPEN
    assert room.review(complaint_id, T.COMPLAINT_REVIEW).status is ApprovalStatus.PENDING
    assert room.confirm(chat, card).state is ActionState.DONE


def test_one_card_waits_in_a_chat(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="approve")
    again = room.prepare(chat, decision="approve")
    assert again["result"] == "The same card waits in this chat already."
    room.prepare(chat, decision="request_changes", comment="Which room?")

    first, second = room.cards(chat)
    assert (first.state, first.end_reason) == (ActionState.ENDED, EndReason.REPLACED)
    assert (second.state, second.effect) == (ActionState.OPEN, ActionEffect.CHANGES_REQUESTED)
    with room.session_factory() as session:
        open_ = session.scalar(
            select(func.count())
            .select_from(PreparedAction)
            .where(
                PreparedAction.conversation_id == chat, PreparedAction.status == ActionStatus.OPEN
            )
        )
    assert open_ == 1


def test_the_assistant_learns_what_became_of_its_card(room: Decisions) -> None:
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="approve")
    room.confirm(chat, room.cards(chat)[0])

    room.ask(chat, ["It is approved."], text="And now?")

    (details,) = [
        json.loads(one.text) for one in room.model.heard[0] if one.text.startswith('{"your_cards')
    ]
    ((card,),) = [details["your_cards_in_this_chat"]]
    assert card["result"] == "The admin confirmed it on the card, and the decision was recorded."


def test_the_card_over_http(room: Decisions, signed_in_app: FastAPI) -> None:
    http = Http(signed_in_app, room.chats.world)
    complaint_id = waiting(room)
    chat = room.about(complaint_id)
    room.prepare(chat, decision="request_changes", comment="Which room?")
    review = room.review(complaint_id, T.COMPLAINT_REVIEW)

    messages = http(Role.ADMIN, f"/conversations/{chat}/messages").json()["items"]
    (shown,) = [one["card"] for one in messages if one["type"] == "card"]
    action = shown["action"]
    assert action["kind"] == "decide_review"
    assert action["review"] == {
        "id": str(review.id),
        "type": "complaint_review",
        "kind": "initial",
        "decision": "changes_requested",
    }
    assert action["version"] == review.version
    assert action["lines"] == [
        {"key": "comment", "label": "Question to the customer", "value": "Which room?"}
    ]

    address = f"/conversations/{chat}/actions/{action['id']}"
    assert http(Role.CUSTOMER, f"{address}/confirm", {"expected_version": 1}).status_code == 404
    stale = http(Role.ADMIN, f"{address}/confirm", {"expected_version": 99})
    assert error_code(stale) == (409, "STALE_VERSION")
    done = http(Role.ADMIN, f"{address}/confirm", {"expected_version": action["version"]})
    assert done.status_code == 200, done.text
    assert (done.json()["state"], done.json()["effect"]) == ("done", "changes_requested")
    assert room.play.complaint_status(complaint_id) is C.AWAITING_CUSTOMER_INFO
