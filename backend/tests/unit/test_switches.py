"""Agents and tools that are off (ADR 0016), and rules that hold for the tools of all agents."""

import json
from dataclasses import replace
from typing import Any

import pytest

from app.ai.context import AnswerContext, Watch
from app.ai.investigation.agent import AgentInvestigator
from app.ai.investigation.search import TOOL_NAME
from app.ai.switches import CHAT_AGENTS, Switches
from app.ai.tools.base import INVALID_ARGUMENTS, UNKNOWN_TOOL, AgentTool, run_tool
from app.application.conversations.run_ports import ToolEnded, ToolStarted
from app.application.investigations.investigator import PlainInvestigator
from app.application.permissions import permissions_for
from app.config import ChatResponder, InvestigationModel, Settings
from app.domain.organizations.enums import Role
from app.main import create_app
from app.workers.workflow import investigator
from devtools.fake_model import Call
from tests.unit.test_agent import ACTOR, Agent, question, result, said

EVERY_TOOL = [
    pytest.param(agent.role, tool, id=f"{agent.role}.{tool.name}")
    for agent in CHAT_AGENTS
    for tool in agent.tools
]
every_tool = pytest.mark.parametrize(("role", "tool"), EVERY_TOOL)


def _switches(agents: str = "", tools: str = "") -> Switches:
    settings = Settings(_env_file=None, agents_off=agents, tools_off=tools)
    return Switches(settings.agents_off, settings.tools_off)


def _names(switches: Switches) -> dict[str, set[str]]:
    return {one.role.value: {tool.name for tool in one.tools} for one in switches.profiles()}


# --- The settings ---------------------------------------------------------------------------


def test_everything_is_on_by_default() -> None:
    switches = _switches()
    assert _names(switches) == {
        agent.role.value: {tool.name for tool in agent.tools} for agent in CHAT_AGENTS
    }
    assert switches.investigates


def test_names_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTS_OFF", " Admin, investigation ,")
    monkeypatch.setenv("TOOLS_OFF", "")
    settings = Settings(_env_file=None)
    assert settings.agents_off == {"admin", "investigation"}
    assert settings.tools_off == frozenset()


@pytest.mark.parametrize(
    ("setting", "name"),
    [
        ("agents_off", "admins"),
        ("tools_off", "create_complaints"),
        # It exists, but not for this agent.
        ("tools_off", "admin.create_complaint"),
    ],
)
def test_a_wrong_name_stops_the_start(setting: str, name: str) -> None:
    settings = Settings(_env_file=None, **{setting: name})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match=f"{setting.upper()} has names that do not exist: {name}"):
        create_app(settings)
    with pytest.raises(ValueError, match="do not exist"):
        investigator(settings, None)  # type: ignore[arg-type]


# --- What is off ----------------------------------------------------------------------------


def test_an_agent_that_is_off_answers_nobody() -> None:
    assert set(_names(_switches(agents="admin"))) == {"customer", "technician"}


def test_a_tool_is_off_for_all_agents_or_for_one() -> None:
    before = _names(_switches())
    name = "get_complaint_details"
    assert {role for role, tools in before.items() if name in tools} == {"customer", "admin"}

    for_all = _names(_switches(tools=name))
    assert [role for role, tools in for_all.items() if name in tools] == []
    for_one = _names(_switches(tools=f"admin.{name}"))
    assert [role for role, tools in for_one.items() if name in tools] == ["customer"]
    # And nothing else has gone.
    assert for_one == before | {"admin": before["admin"] - {name}}


def test_the_model_asks_for_a_tool_that_is_off() -> None:
    (customer, *_) = _switches(
        tools="cancel_complaint, get_my_complaints, get_customer_assets, get_complaint_details"
    ).profiles()
    agent = Agent([Call("cancel_complaint", '{"reason": "x"}')], ["I cannot do that."])

    # It names a complaint, which the app would otherwise look up before the answer.
    outputs = list(agent.responder(customer).answer(question("What about FO-1?")))

    assert result(agent)["error"] == UNKNOWN_TOOL
    assert said(outputs) == "I cannot do that."
    assert not [one for one in outputs if isinstance(one, ToolStarted | ToolEnded)]
    assert "cancel_complaint" not in agent.model.offered
    # The app itself looks nothing up either: only the rules and the question.
    assert len(agent.model.heard[0]) == 2


def test_the_app_does_not_look_up_what_somebody_names() -> None:
    """Before the answer, it looks up the complaints, equipment and jobs that are in the text."""
    text = "What about FO-1, WO-1 and the pump PUMP-01?"
    for profile in _switches().profiles():
        named = {tool.name for tool, _ in profile.named_in(text)}
        assert named
        (switched,) = _switches(tools=", ".join(named)).profiles([profile])
        assert not switched.named_in(text)


@pytest.mark.parametrize(
    "off",
    [
        {"agents_off": "investigation"},
        {"tools_off": TOOL_NAME},
        {"tools_off": f"investigation.{TOOL_NAME}"},
    ],
)
def test_the_investigation_goes_on_without_a_model(off: dict[str, Any]) -> None:
    on: dict[str, Any] = {"_env_file": None, "investigation_model": InvestigationModel.AGENT}
    # Nothing is asked here, so no database is needed.
    factory: Any = None
    assert isinstance(investigator(Settings(**on), factory), AgentInvestigator)
    assert isinstance(investigator(Settings(**on, **off), factory), PlainInvestigator)


def test_the_search_of_the_technician_is_another_one() -> None:
    switches = _switches(tools=f"technician.{TOOL_NAME}")
    assert switches.investigates
    assert TOOL_NAME not in _names(switches)["technician"]


def test_the_app_reads_the_switch() -> None:
    settings = Settings(
        _env_file=None,
        chat_responder=ChatResponder.AGENT,
        xkiro_api_key="made-up",
        agents_off="admin",
    )
    assert create_app(settings).state.runs.roles == {Role.CUSTOMER, Role.TECHNICIAN}


# --- Every tool of every agent --------------------------------------------------------------


@every_tool
def test_every_tool_has_a_permission_of_its_role(role: Role, tool: AgentTool[Any]) -> None:
    assert tool.permissions
    assert tool.permissions <= permissions_for([role])


# Whose data it is, and who asks, never comes from the model.
_NEVER = {"organization_id", "customer_account_id", "user_id", "role", "permissions", "is_admin"}


@every_tool
def test_no_tool_lets_the_model_say_who_somebody_is(role: Role, tool: AgentTool[Any]) -> None:
    assert not _NEVER & set(tool.arguments.model_fields)
    for name in _NEVER:
        answer = _run({tool.name: tool}, role, tool.name, {name: "x"})
        assert json.loads(answer)["error"] == INVALID_ARGUMENTS
        assert f"{name}: Extra inputs are not permitted" in answer


# References of complaints and jobs. Everything else that is free text can be the words of a person,
# and is left out of the record of the answer.
_REFERENCES = {"reference", "job", "follow_up_of", "different_from"}


@every_tool
def test_words_of_people_are_not_in_the_record(role: Role, tool: AgentTool[Any]) -> None:
    free = {
        name
        for name, schema in tool.arguments.model_json_schema()["properties"].items()
        if any(
            one.get("type") == "string" and not {"enum", "const", "format"} & set(one)
            for one in schema.get("anyOf", [schema])
        )
    }
    assert free - _REFERENCES <= tool.private, role


@pytest.mark.parametrize("agent", CHAT_AGENTS, ids=lambda agent: agent.role.value)
def test_the_tools_of_the_others_do_not_exist(agent: Any) -> None:
    own = {tool.name: tool for tool in agent.tools}
    others = {tool.name for other in CHAT_AGENTS for tool in other.tools} - set(own)
    assert others
    for name in others:
        assert json.loads(_run(own, agent.role, name, {}))["error"] == UNKNOWN_TOOL, name


def _run(tools: dict[str, AgentTool[Any]], role: Role, name: str, values: dict[str, object]) -> str:
    asked = question()
    context = AnswerContext(
        question=replace(
            asked,
            actor=replace(ACTOR, roles=frozenset({role}), permissions=permissions_for([role])),
            conversation=replace(asked.conversation, role=role),
        ),
        open_unit_of_work=_no_database,
        watch=Watch(deadline=float("inf")),
    )
    return run_tool(tools, name, values, context).content


def _no_database(*_: object) -> Any:
    raise AssertionError("nothing may be read")
