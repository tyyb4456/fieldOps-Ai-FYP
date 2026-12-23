"""The Customer Agent on real data, with a model that follows a script (ADR 0010)."""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx2
import pytest
from fastapi import FastAPI
from langchain_core.messages import ToolMessage
from pydantic import SecretStr
from sqlalchemy import select

from app.ai.agents.customer import CUSTOMER
from app.ai.ports import ChatModels, TokenLimits
from app.ai.services.responder import AgentResponder
from app.application.context import ActorContext
from app.application.conversations.run_ports import StartedRun
from app.config import ChatResponder, Settings
from app.domain.conversations.enums import (
    ConversationScope,
    RunError,
    RunEventType,
    RunOutcome,
    RunStatus,
    ToolStatus,
)
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import ToolExecution
from app.infrastructure.llm.models import is_unavailable
from app.infrastructure.repositories.runs import SqlRunDirectory
from app.infrastructure.runs import RunPool
from app.main import create_app
from devtools.fake_model import Call, FakeChatModel, Piece
from tests.integration.signin import call
from tests.integration.test_conversations import Chats
from tests.integration.test_endpoints import _second_customer
from tests.integration.test_intake import make_intake
from tests.integration.test_runs import Talk
from tests.integration.test_work import Work
from tests.integration.world import World

pytestmark = pytest.mark.integration
NO_LIMITS = TokenLimits(per_day=10**9, per_person_per_day=10**9)


class Assistant(Talk):
    """``Talk``, but the Customer Agent answers."""

    def __init__(self, chats: Chats) -> None:
        super().__init__(chats)
        self.line.responder_name = "agent"

    def ask(
        self,
        conversation_id: UUID,
        *turns: Sequence[Piece],
        text: str = "How is it going?",
        limits: TokenLimits = NO_LIMITS,
    ) -> StartedRun:
        self.model = FakeChatModel(turns=list(turns))
        self.responder: Any = AgentResponder(
            self.uow,
            self.directory,
            ChatModels(main=self.model, is_unavailable=is_unavailable),
            [CUSTOMER],
            limits,
        )
        run = self.send(conversation_id, text, actor=self.customer)
        self.work()
        return run

    def found(self) -> Any:
        """What the last tool gave to the model."""
        last = self.model.heard[-1][-1]
        assert isinstance(last, ToolMessage)
        return json.loads(last.text)

    def tools(self, run: StartedRun) -> list[tuple[str, dict[str, Any], ToolStatus, str | None]]:
        with self.session_factory() as session:
            rows = session.scalars(select(ToolExecution).where(ToolExecution.run_id == run.run_id))
            return [(row.tool_name, row.arguments, row.status, row.error_code) for row in rows]


@pytest.fixture
def assistant(session_factory: Any, org_a: World) -> Assistant:
    return Assistant(Chats(Work(make_intake(session_factory, org_a))))


def status_of(reference: str) -> Call:
    return Call("get_complaint_status", json.dumps({"reference": reference}))


def stranger(assistant: Assistant, account: UUID) -> ActorContext:
    """Somebody of another customer account in the same organization."""
    return assistant.chats.world.person(Role.CUSTOMER, accounts={account})


# --- What it looks up -----------------------------------------------------------------------


def test_the_status_of_the_complaint_of_this_chat(assistant: Assistant) -> None:
    chat = assistant.chats.known_id
    run = assistant.ask(chat, [Call("get_complaint_status")], ["We are looking at it."])

    answer = assistant.history(chat, assistant.customer)[-1]
    assert (answer.content, answer.outcome) == ("We are looking at it.", RunOutcome.COMPLETED)
    kinds = [event.type for event in assistant.events(run, actor=assistant.customer)]
    # The text is saved in one or more pieces.
    assert list(dict.fromkeys(kinds)) == [
        RunEventType.MESSAGE_STARTED,
        RunEventType.TOOL_CALL_STARTED,
        RunEventType.TOOL_RESULT,
        RunEventType.TEXT_DELTA,
        RunEventType.MESSAGE_COMPLETED,
    ]
    assert assistant.tools(run) == [("get_complaint_status", {}, ToolStatus.SUCCEEDED, None)]
    row = assistant.row(run)
    assert (row.responder, row.model, row.prompt_version) == (
        "agent",
        "fake",
        CUSTOMER.prompt_version,
    )
    assert (row.model_calls, row.input_tokens, row.output_tokens) == (2, 200, 20)
    assert assistant.found()["reference"] == "FO-1"
    # The priority is for the staff, and nobody's name is given to the model.
    everything = json.dumps([[m.text for m in heard] for heard in assistant.model.heard])
    assert "priority" not in everything
    for person in ("admin", "customer", "technician"):
        assert str(getattr(assistant, person, assistant.customer).user_id) not in everything


def test_the_own_complaints(assistant: Assistant) -> None:
    created = assistant.chats.work.intake.create(description="The fan is loud.")
    general = assistant.chats.open(assistant.customer, ConversationScope.COMPLAINT)
    assistant.ask(general.conversation.id, [Call("get_my_complaints")], ["You have some."])

    listed = assistant.found()
    assert "The fan is loud." in [one["problem"] for one in listed["complaints"]]
    assert listed["there_are_more"] is False
    # Otherwise a model says that a finished complaint does not exist.
    assert listed["these_are"] == "only the open ones"
    assert created.complaint_id is not None

    assistant.ask(
        general.conversation.id, [Call("get_my_complaints", '{"finished": true}')], ["None."]
    )
    assert assistant.found()["complaints"] == []
    assert assistant.found()["these_are"] == "only the finished ones"

    # Without a complaint in the chat, the model must say which one.
    assistant.ask(general.conversation.id, [Call("get_complaint_status")], ["Which one?"])
    assert assistant.found()["error"] == "VALIDATION_FAILED"


def test_complaints_of_others_do_not_exist(assistant: Assistant, org_b: World) -> None:
    """Whatever the model asks for: another customer, and another organization."""
    intake = assistant.chats.work.intake
    _, account = _second_customer(assistant.session_factory, assistant.chats.world)
    foreign = intake.create(actor=stranger(assistant, account), asset_id=None, description="Secret")
    reference = intake.row(foreign.complaint_id).reference
    other_organization = make_intake(assistant.session_factory, org_b)
    created = other_organization.create(description="Also secret")
    elsewhere = other_organization.row(created.complaint_id)
    other_organization.set(elsewhere.id, reference="FO-9999")

    chat = assistant.chats.known_id
    for wanted in (reference, "FO-9999", "FO-", "%", "Secret"):
        run = assistant.ask(chat, [status_of(wanted)], ["I cannot find it."])
        assert assistant.found()["error"] == "NOT_FOUND", wanted
        assert assistant.tools(run)[0][2:] == (ToolStatus.FAILED, "NOT_FOUND")
    assistant.ask(chat, [Call("get_my_complaints")], ["Here."])
    assert "ecret" not in json.dumps(assistant.found())

    # The own one works, however it is written.
    assistant.ask(chat, [status_of(" fo-1 ")], ["Here."])
    assert assistant.found()["reference"] == "FO-1"


def test_a_customer_who_is_also_an_admin_sees_only_their_own(assistant: Assistant) -> None:
    _, account = _second_customer(assistant.session_factory, assistant.chats.world)
    assistant.chats.work.intake.create(
        actor=stranger(assistant, account), asset_id=None, description="Secret"
    )
    both = replace(
        assistant.customer,
        roles=frozenset({Role.CUSTOMER, Role.ADMIN}),
        permissions=assistant.customer.permissions | assistant.admin.permissions,
    )
    assistant.customer = both
    assistant.ask(assistant.chats.known_id, [Call("get_my_complaints")], ["Here."])
    assert "Secret" not in json.dumps(assistant.found())


# --- When it does not work ------------------------------------------------------------------


def test_nothing_is_lost_when_the_provider_is_down(assistant: Assistant) -> None:
    chat = assistant.chats.known_id
    run = assistant.ask(chat, [httpx2.ConnectError("no network")], text="Is it fixed?")

    row = assistant.row(run)
    assert (row.status, row.error_code) == (RunStatus.FAILED, RunError.ASSISTANT_UNAVAILABLE)
    last = assistant.events(run, actor=assistant.customer)[-1]
    assert last.payload["code"] == "ASSISTANT_UNAVAILABLE"
    assert "Is it fixed?" in [one.content for one in assistant.history(chat, assistant.customer)]

    assistant.model.turns = [["Yes."]]
    again = assistant.retry(run, actor=assistant.customer)
    assistant.work()
    assert assistant.row(again).status is RunStatus.COMPLETED


def test_the_limits_for_one_day(assistant: Assistant, org_b: World) -> None:
    chat = assistant.chats.known_id
    directory = SqlRunDirectory(assistant.session_factory)
    person = assistant.customer.user_id
    assert person is not None
    before = directory.tokens_today(person)
    run = assistant.ask(chat, ["Hello."])

    after = directory.tokens_today(person)
    assert (after.person - before.person, after.everybody - before.everybody) == (110, 110)
    somebody_else = directory.tokens_today(org_b.customer_id)
    assert (somebody_else.person, somebody_else.everybody) == (0, after.everybody)

    for limits in (
        TokenLimits(per_day=10**9, per_person_per_day=after.person),
        TokenLimits(per_day=after.everybody, per_person_per_day=10**9),
    ):
        refused = assistant.ask(chat, ["Hello."], limits=limits)
        assert assistant.row(refused).error_code is RunError.ASSISTANT_UNAVAILABLE
        assert assistant.model.heard == []

    # Yesterday does not count.
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    assistant.set(run, created_at=midnight - timedelta(seconds=1))
    assert directory.tokens_today(person).person == before.person


# --- Who can talk with it -------------------------------------------------------------------


def test_the_whole_way_with_the_agent_in_the_background(
    assistant: Assistant, signed_in_app: FastAPI
) -> None:
    model = FakeChatModel(turns=[[Call("get_complaint_status")], ["All good."]])
    responder = AgentResponder(
        assistant.uow,
        assistant.directory,
        ChatModels(main=model, is_unavailable=is_unavailable),
        [CUSTOMER],
        NO_LIMITS,
    )
    pool = RunPool(assistant.session_factory, responder)
    assert pool.roles == {Role.CUSTOMER}
    pool.start()
    try:
        signed_in_app.state.runs = pool
        world = assistant.chats.world
        answer = call(
            signed_in_app,
            world.clerk[Role.CUSTOMER],
            f"/api/v1/conversations/{assistant.chats.known_id}/messages",
            method="POST",
            json={"message": "How is it going?"},
            headers={"Idempotency-Key": "agent-over-http"},
        )
    finally:
        pool.stop()
    assert "All" in answer.text
    assert answer.text.count("event: message_completed") == 1


def test_without_a_key_the_app_starts_and_hides_the_chat() -> None:
    settings = Settings(_env_file=None, chat_responder=ChatResponder.AGENT)
    assert settings.xkiro_api_key is None
    assert create_app(settings).state.runs.roles == frozenset()

    with_key = settings.model_copy(update={"xkiro_api_key": SecretStr("made-up")})
    assert create_app(with_key).state.runs.roles == {
        Role.CUSTOMER,
        Role.ADMIN,
        Role.TECHNICIAN,
    }
