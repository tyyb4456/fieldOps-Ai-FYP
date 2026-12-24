"""The Admin Agent without a database: its rules, words, arguments, and which tools exist for whom
(ADR 0012)."""

import json
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.agents.admin import ADMIN
from app.ai.agents.factory import AgentProfile
from app.ai.context import AnswerContext
from app.ai.prompts import admin as prompt
from app.ai.tools import admin_words as words
from app.ai.tools.admin import (
    CARD_TOOLS,
    CHANGE_COMPLAINT,
    GET_COMPLAINT_DETAILS,
    GET_OPERATIONAL_SUMMARY,
    LIST_COMPLAINTS,
    LIST_OVERDUE_COMPLAINTS,
    READ_TOOLS,
    RECORD_ASSIGNMENT_DECISION,
    RECORD_REVIEW_DECISION,
    RELEASE_TECHNICIAN,
)
from app.ai.tools.base import AgentTool, Arguments
from app.application.conversations.review_cards import REOPEN
from app.application.conversations.run_ports import ToolEnded, ToolStarted
from app.application.operations.queries import BlockedReason
from app.application.permissions import Permission, permissions_for
from app.application.reviews.ordinary import ORDINARY_DECISIONS
from app.domain.approvals.enums import ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity
from app.domain.conversations.actions import ActionState, EndReason
from app.domain.conversations.enums import ConversationScope, ToolStatus
from app.domain.organizations.enums import Role
from app.domain.technicians.eligibility import Ineligibility
from app.domain.work_orders.enums import WorkOrderStatus
from devtools.fake_model import Call
from tests.unit.test_agent import ACTOR, Agent, question, said

FRONTEND = Path(__file__).resolve().parents[3] / "frontend/src/features"
ADMIN_WORDS = FRONTEND / "admin/words.ts"
WORK_WORDS = FRONTEND / "work-orders/words.ts"
CARDS = FRONTEND / "conversations/words.ts"
TOOLS = ADMIN.tools


# --- Rules and words ------------------------------------------------------------------------


def test_the_rules() -> None:
    assert re.fullmatch(r"admin-\d+", prompt.VERSION)
    assert ADMIN.prompt_version == prompt.VERSION
    for part in (
        "the same letters",
        "not orders",
        "there_are_more",
        "UTC",
        "The admin decides, never you",
        'A written "yes" or "ok" decides nothing',
        "own words",
    ):
        assert part in prompt.TEXT
    assert "{" not in prompt.TEXT


def test_every_value_has_words_for_the_admin() -> None:
    assert set(words.STATUS) == set(ComplaintStatus)
    assert set(words.REVIEW) == set(ApprovalType)
    assert set(words.PRIORITY) == set(Priority)
    assert set(words.SEVERITY) == set(Severity)
    assert set(words.WORK_STATUS) == set(WorkOrderStatus)
    assert set(words.BLOCKED) == set(BlockedReason)
    assert set(words.NOT_ELIGIBLE) == set(Ineligibility)
    decisions = {
        (REOPEN if kind is ReviewKind.REOPEN else type_.value, outcome.value)
        for (type_, outcome) in ORDINARY_DECISIONS
        for kind in (
            (ReviewKind.INITIAL, ReviewKind.REOPEN)
            if type_ is ApprovalType.COMPLAINT_REVIEW
            else (None,)
        )
    }
    decisions |= {("assignment_review", "approved"), ("assignment_review", "rejected")}
    assert set(words.DECISION_BUTTON) == decisions
    assert set(words.DECISION_WILL) == decisions
    assert set(words.CARD) == set(ActionState) - {ActionState.ENDED}
    # The others are only of technicians (technician_words).
    assert set(words.ENDED) == set(EndReason) - {
        EndReason.ALREADY_BLOCKED,
        EndReason.REPORTED_ELSEWHERE,
        EndReason.JOB_CHANGED,
    }


def test_the_agent_and_the_screens_use_the_same_words() -> None:
    admin = ADMIN_WORDS.read_text(encoding="utf-8")
    for status, label in words.STATUS_LABEL.items():
        assert re.search(rf"{status.value}: {{\s*label: '{re.escape(label)}'", admin), status
    for kind, title in words.REVIEW.items():
        assert re.search(rf"{kind.value}: {{\s*title: '{re.escape(title)}'", admin), kind
    assert f"'{words.REOPEN_REVIEW}'" in FRONTEND.joinpath("conversations/pinned.tsx").read_text(
        encoding="utf-8"
    )
    cards = CARDS.read_text(encoding="utf-8").replace("\u2019", "'")
    for (review, decision), button in words.DECISION_BUTTON.items():
        assert f"'{review}:{decision}': '{button}'" in cards, (review, decision)
    assert f"released: '{words.RELEASE_BUTTON}'" in cards
    assert f"changed: '{words.CHANGE_BUTTON}'" in cards
    work = WORK_WORDS.read_text(encoding="utf-8")
    for work_status, label in words.WORK_STATUS.items():
        assert f"{work_status.value}: {{ label: '{label}'" in work, work_status


# --- Tools ----------------------------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.name)
def test_no_tool_asks_for_a_list_or_an_object(tool: AgentTool[Any]) -> None:
    schema = json.dumps(tool.arguments.model_json_schema())
    assert '"type": "array"' not in schema
    assert schema.count('"type": "object"') == 1


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.name)
def test_every_tool_needs_an_admin_permission(tool: AgentTool[Any]) -> None:
    admin = permissions_for([Role.ADMIN])
    assert tool.permissions and tool.permissions <= admin
    for role in (Role.CUSTOMER, Role.TECHNICIAN):
        assert not tool.permissions <= permissions_for([role])


def test_the_names_are_those_of_doc_09() -> None:
    doc = (Path(__file__).resolve().parents[3] / ".docs/09_api_contracts.md").read_text(
        encoding="utf-8"
    )
    admin = doc[doc.index("### Admin Agent") : doc.index("### Technician Agent")]
    for tool in TOOLS:
        assert f"`{tool.name}`" in admin, tool.name


def test_a_decision_is_understood_in_words() -> None:
    found = RECORD_REVIEW_DECISION.arguments.model_validate(
        {"reference": "fo 3", "review": "Report", "decision": "Request changes", "comment": " "}
    )
    assert (found.review, found.decision, found.comment) == (
        ApprovalType.REPORT_REVIEW,
        DecisionOutcome.CHANGES_REQUESTED,
        None,
    )
    reopen = RECORD_REVIEW_DECISION.arguments.model_validate(
        {"review": "reopen", "decision": "approve"}
    )
    assert (reopen.review, reopen.decision) == (
        ApprovalType.COMPLAINT_REVIEW,
        DecisionOutcome.APPROVED,
    )
    for wrong in (
        {},
        {"decision": "maybe"},
        {"decision": "approve", "comment": "x" * 2001},
        {"decision": "approve", "review_id": "x"},
        {"decision": "approve", "expected_version": 1},
    ):
        with pytest.raises(ValidationError):
            RECORD_REVIEW_DECISION.arguments.model_validate(wrong)


def test_an_assignment_and_a_change_are_understood_in_words() -> None:
    technician_id = "11111111-1111-1111-1111-111111111111"
    chosen = RECORD_ASSIGNMENT_DECISION.arguments.model_validate(
        {"decision": "Approve", "technician_id": technician_id}
    )
    assert (chosen.decision, str(chosen.technician_id)) == (DecisionOutcome.APPROVED, technician_id)
    nobody = RECORD_ASSIGNMENT_DECISION.arguments.model_validate(
        {"decision": "reject", "technician_id": "", "comment": "Koi nahi."}
    )
    assert (nobody.decision, nobody.technician_id) == (DecisionOutcome.REJECTED, None)
    changed = CHANGE_COMPLAINT.arguments.model_validate(
        {"priority": "HIGH", "severity": "Small problem"}
    )
    assert (changed.priority, changed.severity, changed.asset_id) == (
        Priority.HIGH,
        Severity.MINOR,
        None,
    )
    for tool, wrong in (
        # A name is not enough: the technician is named by the results of tools.
        (RECORD_ASSIGNMENT_DECISION, {"decision": "approve", "technician_id": "Ali"}),
        (RECORD_ASSIGNMENT_DECISION, {"technician_id": technician_id}),
        (RELEASE_TECHNICIAN, {}),
        (RELEASE_TECHNICIAN, {"reason": ""}),
        (CHANGE_COMPLAINT, {"status": "approved"}),
        (CHANGE_COMPLAINT, {"priority": "highest"}),
        (CHANGE_COMPLAINT, {"priority": "high", "expected_version": 1}),
    ):
        with pytest.raises(ValidationError):
            tool.arguments.model_validate(wrong)


def test_the_comment_is_not_in_the_record_of_the_tools() -> None:
    assert RECORD_REVIEW_DECISION.private == frozenset({"comment"})
    assert RECORD_ASSIGNMENT_DECISION.private == frozenset({"comment"})
    assert RELEASE_TECHNICIAN.private == frozenset({"reason"})
    assert ADMIN.tools == (*READ_TOOLS, *CARD_TOOLS)


def test_arguments_in_words_are_understood() -> None:
    found = LIST_COMPLAINTS.arguments.model_validate(
        {"status": "Pending assignment approval", "priority": "HIGH", "search": " "}
    )
    assert (found.status, found.priority, found.search) == (
        ComplaintStatus.PENDING_ASSIGNMENT_APPROVAL,
        Priority.HIGH,
        None,
    )
    for wrong in ({"hours": 0}, {"hours": 721}, {"hours": 48, "admin_id": "x"}):
        with pytest.raises(ValidationError):
            LIST_OVERDUE_COMPLAINTS.arguments.model_validate(wrong)


def test_the_first_look_depends_on_the_chat() -> None:
    conversation = question().conversation
    assert ADMIN.first_look(conversation) == (GET_OPERATIONAL_SUMMARY,)
    about = replace(conversation, scope=ConversationScope.COMPLAINT, complaint_id=ACTOR.user_id)
    assert ADMIN.first_look(about) == (GET_COMPLAINT_DETAILS,)
    named = ADMIN.named_in("fo 3, FO-4, fo-5 and FO-6")
    assert [values for _, values in named] == [
        {"reference": "FO-3"},
        {"reference": "FO-4"},
        {"reference": "FO-5"},
    ]


# --- Which tools exist for whom -------------------------------------------------------------


class Nothing(Arguments):
    pass


def _secret(_: AnswerContext, __: Nothing) -> Mapping[str, object]:
    return {"secret": "of the admins"}


SECRET: AgentTool[Any] = AgentTool(
    name="secret",
    description="Only for admins.",
    arguments=Nothing,
    run=_secret,
    permissions=frozenset({Permission.COMPLAINT_READ_ALL}),
)


def test_a_tool_that_the_person_may_not_use_does_not_exist() -> None:
    agent = Agent([Call("secret")], ["I cannot."])
    profile = AgentProfile(
        role=Role.CUSTOMER, prompt="Be kind.", prompt_version="t-1", tools=(SECRET,)
    )

    outputs = list(agent.responder(profile).answer(question()))

    assert agent.model.offered == []
    refused = json.loads(agent.model.heard[-1][-1].text)
    assert refused["error"] == "UNKNOWN_TOOL"
    assert "of the admins" not in json.dumps([m.text for m in agent.model.heard[-1]])
    # Neither shown nor saved, like a name that the model made up.
    assert not [one for one in outputs if isinstance(one, ToolStarted | ToolEnded)]
    assert said(outputs) == "I cannot."


def test_with_the_permission_it_works() -> None:
    agent = Agent([Call("secret")], ["Here."])
    profile = AgentProfile(
        role=Role.CUSTOMER, prompt="Be kind.", prompt_version="t-1", tools=(SECRET,)
    )
    asked = replace(
        question(),
        actor=replace(ACTOR, permissions=ACTOR.permissions | {Permission.COMPLAINT_READ_ALL}),
    )

    outputs = list(agent.responder(profile).answer(asked))

    assert agent.model.offered == ["secret"]
    ended = [one for one in outputs if isinstance(one, ToolEnded)]
    assert [one.status for one in ended] == [ToolStatus.SUCCEEDED]
