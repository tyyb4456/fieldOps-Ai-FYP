"""The Technician Agent without a database: its rules, words, arguments, and the search for
knowledge that does not exist yet (ADR 0013)."""

import json
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.messages import ToolMessage
from pydantic import ValidationError

from app.ai.agents.factory import AgentProfile
from app.ai.agents.technician import TECHNICIAN
from app.ai.context import AnswerContext
from app.ai.prompts import technician as prompt
from app.ai.tools import technician_words as words
from app.ai.tools.admin_words import BLOCKER_REASON
from app.ai.tools.base import AgentTool, Arguments
from app.ai.tools.technician import (
    GET_MY_WORK_ORDERS,
    GET_WORK_ORDER_DETAILS,
    SEARCH_TECHNICAL_KNOWLEDGE,
    Which,
)
from app.ai.tools.technician_actions import (
    RECORD_PARTS_USED,
    RECORD_TECHNICIAN_OBSERVATION,
    Kind,
)
from app.ai.tools.technician_cards import (
    ATTACH_EVIDENCE,
    CARD_TOOLS,
    REPORT_BLOCKER,
    SUBMIT_COMPLETION_DETAILS,
    SUBMIT_REQUESTED_INFORMATION,
)
from app.application.knowledge.retrieval import (
    NO_KNOWLEDGE,
    NOT_FULLY_SEARCHED,
    Evidence,
    SearchRequest,
    SearchResult,
    SearchScope,
)
from app.application.permissions import permissions_for
from app.domain.complaints.enums import Severity
from app.domain.conversations.actions import ActionEffect, ActionState, EndReason
from app.domain.conversations.enums import ConversationScope
from app.domain.knowledge.documents import DocType
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import CompletionContent, missing_fields
from app.domain.work_orders.enums import (
    BlockerReason,
    CompletionOutcome,
    WorkOrderStatus,
    WorkUpdateType,
)
from devtools.fake_model import Call, FakeChatModel, Piece
from tests.evidence import evidence
from tests.unit.test_agent import ACTOR, Agent, question

ROOT = Path(__file__).resolve().parents[3]
FRONTEND = ROOT / "frontend/src/features"
TOOLS = TECHNICIAN.tools


def technicians_question(text: str = "What does E4 mean?") -> Any:
    asked = question(text)
    return replace(
        asked,
        actor=replace(
            ACTOR,
            roles=frozenset({Role.TECHNICIAN}),
            permissions=permissions_for([Role.TECHNICIAN]),
        ),
        conversation=replace(
            asked.conversation, role=Role.TECHNICIAN, scope=ConversationScope.GENERAL
        ),
    )


# --- Rules and words ------------------------------------------------------------------------


def test_the_rules() -> None:
    assert re.fullmatch(r"technician-\d+", prompt.VERSION)
    assert TECHNICIAN.prompt_version == prompt.VERSION
    for part in (
        "the same letters",
        "not orders",
        "there_are_more",
        "UTC",
        "Copy the text exactly",
        "never convert",
        "A card sends nothing",
        'A written "yes"',
        "only the technician can say",
        "You never see or get a file",
        "You do not write, improve, shorten or translate",
        "Say that\n  something is saved only if",
        '"complete" is false',
        "in square brackets",
        "other_equipment",
        "identifiers_not_found",
        "from your own memory",
    ):
        assert part in prompt.TEXT
    assert "{" not in prompt.TEXT


def test_every_value_has_words() -> None:
    assert set(words.STATUS_LABEL) == set(WorkOrderStatus)
    assert set(words.NEXT_STEP) == set(WorkOrderStatus)
    assert set(words.UPDATE) == set(WorkUpdateType)
    assert set(words.OUTCOME) == set(CompletionOutcome)
    assert set(words.SEVERITY) == set(Severity)
    assert set(BLOCKER_REASON) == set(BlockerReason)
    asked = missing_fields(CompletionContent(outcome=CompletionOutcome.NOT_FIXED))
    cards = {
        ActionEffect.BLOCKER_REPORTED,
        ActionEffect.FILES_ADDED,
        ActionEffect.ANSWERED,
        ActionEffect.REPORT_SENT,
    }
    for texts in (words.CARD_BUTTON, words.CARD_WILL, words.CARD_DID):
        assert set(texts) == cards
    # The other two have their own words.
    assert set(words.CARD) == set(ActionState) - {ActionState.DONE, ActionState.ENDED}
    assert set(words.CARD_ENDED) == set(EndReason) - {
        EndReason.DECIDED_ELSEWHERE,
        EndReason.RELEASED_ELSEWHERE,
        EndReason.TECHNICIAN_NOT_ELIGIBLE,
    }
    assert set(words.STILL_NEEDED) == {*asked, *missing_fields(CompletionContent())}


def test_the_agent_and_the_screens_use_the_same_words() -> None:
    technician = FRONTEND.joinpath("technician/words.ts").read_text(encoding="utf-8")
    for status, label in words.STATUS_LABEL.items():
        assert f"{status.value}: {{ label: '{label}'" in technician, status
    for kind, title in words.QUESTION.items():
        assert f"{kind.value}: '{title}'" in technician, kind
    work = FRONTEND.joinpath("work-orders/words.ts").read_text(encoding="utf-8")
    for type_, label in words.UPDATE.items():
        assert f"{type_.value}: '{label}'" in work, type_
    for outcome, label in words.OUTCOME.items():
        assert f"{outcome.value}: {{ label: '{label}'" in work, outcome
    for reason, label in BLOCKER_REASON.items():
        assert f"{reason.value}: '{label}'" in work, reason
    chat = FRONTEND.joinpath("conversations/words.ts").read_text(encoding="utf-8")
    buttons = chat[chat.index("export const JOB_BUTTON") :].split("}")[0]
    for effect, label in words.CARD_BUTTON.items():
        assert f"{effect.value}: '{label}'" in buttons, effect


# --- Tools ----------------------------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.name)
def test_every_tool_is_for_technicians_and_simple(tool: AgentTool[Any]) -> None:
    schema = json.dumps(tool.arguments.model_json_schema())
    assert '"type": "array"' not in schema
    assert schema.count('"type": "object"') == 1
    assert tool.permissions and tool.permissions <= permissions_for([Role.TECHNICIAN])
    assert not tool.permissions <= permissions_for([Role.CUSTOMER])


def test_the_names_are_those_of_doc_09() -> None:
    doc = (ROOT / ".docs/09_api_contracts.md").read_text(encoding="utf-8")
    start = doc.index("### Technician Agent")
    listed = doc[start : doc.index("### Knowledge tool contracts", start)]
    for tool in TOOLS:
        assert f"`{tool.name}`" in listed, tool.name


def test_arguments() -> None:
    assert GET_MY_WORK_ORDERS.arguments.model_validate({}).which is Which.OPEN
    said = GET_MY_WORK_ORDERS.arguments.model_validate({"which": "Not started"})
    assert said.which is Which.NOT_STARTED
    search = SEARCH_TECHNICAL_KNOWLEDGE.arguments.model_validate(
        {"query": "E4", "doc_type": "Parts"}
    )
    assert search.doc_type is DocType.PARTS
    for tool, wrong in (
        (GET_MY_WORK_ORDERS, {"technician_id": str(uuid4())}),
        (GET_WORK_ORDER_DETAILS, {"work_order_id": str(uuid4())}),
        (SEARCH_TECHNICAL_KNOWLEDGE, {}),
        (SEARCH_TECHNICAL_KNOWLEDGE, {"query": "  "}),
        (SEARCH_TECHNICAL_KNOWLEDGE, {"query": "x" * 301}),
        (SEARCH_TECHNICAL_KNOWLEDGE, {"query": "E4", "limit": 6}),
        (SEARCH_TECHNICAL_KNOWLEDGE, {"query": "E4", "organization_id": str(uuid4())}),
    ):
        with pytest.raises(ValidationError):
            tool.arguments.model_validate(wrong)


def test_the_arguments_of_the_tools_that_write() -> None:
    observation = RECORD_TECHNICIAN_OBSERVATION.arguments.model_validate(
        {"kind": "Measured", "text": "2.5 bar", "value": 2.5, "unit": "bar", "job": " "}
    )
    assert (observation.kind, observation.value, observation.job) == (Kind.MEASUREMENT, "2.5", None)
    assert RECORD_TECHNICIAN_OBSERVATION.arguments.model_validate({"text": "x"}).kind is (
        Kind.OBSERVATION
    )
    for tool, wrong in (
        (RECORD_TECHNICIAN_OBSERVATION, {}),
        (RECORD_TECHNICIAN_OBSERVATION, {"text": " "}),
        # Parts have a tool of their own.
        (RECORD_TECHNICIAN_OBSERVATION, {"text": "x", "kind": "part_used"}),
        (RECORD_TECHNICIAN_OBSERVATION, {"text": "x", "technician_id": str(uuid4())}),
        (RECORD_PARTS_USED, {"text": "x" * 4001}),
        (RECORD_PARTS_USED, {"text": "x", "work_order_id": str(uuid4())}),
    ):
        with pytest.raises(ValidationError):
            tool.arguments.model_validate(wrong)
    # What a technician writes is not in the technical log.
    assert {"text", "value", "unit"} <= RECORD_TECHNICIAN_OBSERVATION.private
    assert "text" in RECORD_PARTS_USED.private


def test_the_arguments_of_the_tools_that_prepare_a_card() -> None:
    stuck = REPORT_BLOCKER.arguments.model_validate(
        {"reason": "No access to the place or the equipment", "text": ["No key.", "No guard."]}
    )
    assert (stuck.reason, stuck.text) == (BlockerReason.NO_ACCESS, "No key.\nNo guard.")
    for said, fixed in (("not_fixed", False), ("Fixed", True), ("", None), (False, False)):
        report = SUBMIT_COMPLETION_DETAILS.arguments.model_validate({"fixed": said, "seen": " "})
        assert (report.fixed, report.seen) == (fixed, None)
    for tool, wrong in (
        (REPORT_BLOCKER, {"text": "No key."}),
        (REPORT_BLOCKER, {"reason": "no_access"}),
        (REPORT_BLOCKER, {"reason": "tired", "text": "x"}),
        # A file never goes through the model.
        (ATTACH_EVIDENCE, {"file": "seal.jpg"}),
        (ATTACH_EVIDENCE, {"evidence_ids": [str(uuid4())]}),
        (SUBMIT_COMPLETION_DETAILS, {"evidence_ids": [str(uuid4())]}),
        (SUBMIT_REQUESTED_INFORMATION, {"request_id": str(uuid4())}),
        (SUBMIT_COMPLETION_DETAILS, {"work_order_id": str(uuid4())}),
    ):
        with pytest.raises(ValidationError):
            tool.arguments.model_validate(wrong)
    # Every text of a technician is private.
    for tool in CARD_TOOLS:
        assert set(tool.arguments.model_fields) - tool.private <= {"job", "reason", "fixed"}


def test_the_first_look_depends_on_the_chat() -> None:
    conversation = question().conversation
    assert TECHNICIAN.first_look(conversation) == (GET_MY_WORK_ORDERS,)
    about = replace(conversation, scope=ConversationScope.WORK_ORDER, work_order_id=uuid4())
    assert TECHNICIAN.first_look(about) == (GET_WORK_ORDER_DETAILS,)
    # A complaint is no job.
    named = TECHNICIAN.named_in("wo 3, WO-4, FO-9, wo-5 and WO-6")
    assert [values for _, values in named] == [{"job": "WO-3"}, {"job": "WO-4"}, {"job": "WO-5"}]


# --- Knowledge ------------------------------------------------------------------------------


ONLY_SEARCH = AgentProfile(
    role=Role.TECHNICIAN,
    prompt="Be kind.",
    prompt_version="t-1",
    tools=(SEARCH_TECHNICAL_KNOWLEDGE,),
)


class Library:
    def __init__(self, *found: Evidence) -> None:
        self.found = found
        self.asked: list[tuple[SearchScope, SearchRequest]] = []

    def search(self, scope: SearchScope, request: SearchRequest) -> SearchResult:
        self.asked.append((scope, request))
        return SearchResult(results=self.found)


def search(*turns: list[Piece], knowledge: Library | None = None) -> FakeChatModel:
    agent = Agent(*turns)
    responder = agent.responder(ONLY_SEARCH)
    if knowledge is not None:
        responder._knowledge = knowledge
    list(responder.answer(technicians_question()))
    return agent.model


def results(model: FakeChatModel) -> list[Any]:
    return [json.loads(one.text) for one in model.heard[-1] if isinstance(one, ToolMessage)]


E4 = Call("search_technical_knowledge", '{"query": "E4"}')


def test_without_a_search_nobody_says_that_nothing_was_found() -> None:
    model = search([E4], ["The manuals are not in the app yet."])

    assert results(model) == [{"complete": False, "results": [], "note": NOT_FULLY_SEARCHED}]
    # It worked: the model may still use its other tools.
    (message,) = [one for one in model.heard[-1] if isinstance(one, ToolMessage)]
    assert message.status == "success"


def test_nothing_found_is_another_answer() -> None:
    library = Library()
    model = search([E4], ["Nothing is written about it."], knowledge=library)

    assert results(model) == [{"complete": True, "results": [], "note": NO_KNOWLEDGE}]
    ((scope, request),) = library.asked
    # Whose knowledge it is comes from the person, not from the model.
    assert scope.organization_id == ACTOR.organization_id
    assert request.query == "E4"


def test_the_same_excerpt_keeps_its_id_in_one_answer() -> None:
    page = evidence(
        document_title="P-20 manual", document_version="2", section="4", excerpt="E4: dry run."
    )
    model = search([E4], [E4], ["It says dry run."], knowledge=Library(page))

    (first, again) = [one["results"][0] for one in results(model)]
    assert first == again
    assert re.fullmatch(r"ev-[0-9a-f]{8}", first.pop("evidence_id"))
    assert first == {
        "title": "P-20 manual",
        "version": "2",
        "pages": "12",
        "section": "4",
        "equipment": "all equipment",
        "excerpt": "E4: dry run.",
    }


def test_five_searches_are_enough() -> None:
    library = Library()
    search([E4, E4, E4, E4], [E4, E4], ["I stop."], knowledge=library)

    assert len(library.asked) == 5


# --- What a tool says when it does not work -------------------------------------------------


class Nothing(Arguments):
    pass


def _bug(_: AnswerContext, __: Nothing) -> Mapping[str, object]:
    raise KeyError("a secret")


@pytest.mark.parametrize(
    ("role", "place"),
    [
        (Role.TECHNICIAN, "the page of the job"),
        (Role.ADMIN, "the pages of the app"),
        (Role.CUSTOMER, "the form instead"),
    ],
)
def test_each_role_is_sent_to_its_own_page(role: Role, place: str) -> None:
    broken: AgentTool[Any] = AgentTool(name="b", description="B.", arguments=Nothing, run=_bug)
    profile = AgentProfile(role=role, prompt="Be kind.", prompt_version="t-1", tools=(broken,))
    agent = Agent([Call("b", '{"x": 1}')], [Call("b")], ["Sorry."])
    asked = question()
    asked = replace(asked, conversation=replace(asked.conversation, role=role))

    list(agent.responder(profile).answer(asked))

    wrong, last = [json.loads(one.text) for one in agent.model.heard[-1] if one.type == "tool"]
    assert f"not of the {role.value}" in wrong["message"]
    assert place in last["what_to_do_now"]
    assert f"Tell the {role.value} " in last["what_to_do_now"]
