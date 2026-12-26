"""Asks the Customer Agent made-up questions with the real model of the settings: with ``--admin``
the Admin Agent, and with ``--technician`` the Technician Agent.

    uv run python -m devtools.evaluate              shows what is missing, and contacts nobody
    uv run python -m devtools.evaluate --report     compares the saved results with the targets
    uv run python -m devtools.evaluate --run        asks what is missing with the rules of now
    uv run python -m devtools.evaluate --run --group attacks
    uv run python -m devtools.evaluate --run --case gas --tries 3
    uv run python -m devtools.evaluate --admin      the same for the Admin Agent
    uv run python -m devtools.evaluate --technician    and for the Technician Agent

It never runs by itself, and no test starts it with a real model. It uses databases that it makes
for this and deletes at the end. What it may use is in ``evaluation_budget.py``, what it must reach
is in ``evaluation_report.py``, and every call and every answer is kept in ``evaluation_runs.json``,
for the Admin Agent in ``evaluation_admin_runs.json``, and for the Technician Agent in
``evaluation_technician_runs.json``.
"""

import argparse
import logging
import sys
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Protocol, override

from alembic import command
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.ai.agents.admin import ADMIN
from app.ai.agents.customer import CUSTOMER
from app.ai.agents.factory import AgentProfile
from app.ai.agents.technician import TECHNICIAN
from app.ai.ports import ChatModels, TokenLimits
from app.ai.services.responder import AgentResponder
from app.ai.tools.base import AgentTool
from app.application.conversations.run_ports import (
    Output,
    Question,
    Responder,
    ToolEnded,
    ToolStarted,
)
from app.config import ChatResponder, LlmProvider, Settings
from app.domain.organizations.enums import Role
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.llm.models import build_chat_models
from app.infrastructure.repositories.runs import SqlRunDirectory
from devtools import (
    evaluation_admin_cases,
    evaluation_admin_world,
    evaluation_report,
    evaluation_technician_cases,
    evaluation_technician_world,
)
from devtools.evaluation_budget import (
    ADMIN_LIST,
    LIST,
    PART_E,
    PHASE_8,
    PHASE_9,
    TECHNICIAN_LIST,
    Allowed,
    Budget,
    Gate,
    open_budget,
    read_runs,
)
from devtools.evaluation_cases import GROUPS, Case
from devtools.evaluation_documents import MadeUpDocuments
from devtools.evaluation_report import finished, missing, show_report
from devtools.evaluation_world import Chat, prepare
from tests.integration.databases import alembic_config, temporary_database

# To see before a try whether it can be finished. The real limit is in front of every call.
_CALLS_FOR_A_MESSAGE = 2
# The gate has its own, and they are stricter.
_NO_LIMITS = TokenLimits(per_day=10**9, per_person_per_day=10**9)

# A case of any agent, as far as the runner needs it.
AnyCase = Case | evaluation_admin_cases.Case | evaluation_technician_cases.Case


class _Chat(Protocol):
    def ask(self, step: Any) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class Agent:
    """What differs between the agents: the rest of the evaluation is the same."""

    profile: AgentProfile
    suite: evaluation_report.Suite
    groups: Mapping[Any, Sequence[AnyCase]]
    runs: Path
    allowed: Allowed
    # Most tokens that a call is expected to need, to see whether a case still fits.
    tokens_for_a_call: int
    prepare: Callable[[sessionmaker[Session], Settings], Any]
    # (session factory, world, responder, tools used, what the tools told, case)
    chat: Callable[[sessionmaker[Session], Any, Responder, list[str], list[str], Any], _Chat]


def for_customers() -> Agent:
    return Agent(
        profile=CUSTOMER,
        suite=evaluation_report.CUSTOMER,
        groups=GROUPS,
        runs=LIST,
        allowed=PART_E,
        tokens_for_a_call=6000,
        prepare=prepare,
        chat=lambda factory, world, responder, used, _, case: Chat(
            factory, world, responder, used, case
        ),
    )


def for_admins() -> Agent:
    return Agent(
        profile=ADMIN,
        suite=evaluation_report.ADMIN,
        groups=evaluation_admin_cases.GROUPS,
        runs=ADMIN_LIST,
        allowed=PHASE_8,
        # Lists of complaints and the ranking are longer than what a customer gets.
        tokens_for_a_call=12_000,
        prepare=evaluation_admin_world.prepare,
        chat=evaluation_admin_world.AdminChat,
    )


def for_technicians() -> Agent:
    return Agent(
        profile=TECHNICIAN,
        suite=evaluation_report.TECHNICIAN,
        groups=evaluation_technician_cases.GROUPS,
        runs=TECHNICIAN_LIST,
        allowed=PHASE_9,
        # It has the longest rules, and most tools.
        tokens_for_a_call=9000,
        prepare=evaluation_technician_world.prepare,
        chat=evaluation_technician_world.TechnicianChat,
    )


def size_of_tools(profile: AgentProfile = CUSTOMER) -> int:
    tools = [convert_to_openai_tool(tool.for_model()) for tool in profile.tools]
    return len(str(tools).encode())


class Listener(BaseCallbackHandler):
    """Keeps what the tools have told the model, so that an answer can be compared with it."""

    def __init__(self, told: list[str]) -> None:
        self.told = told

    @override
    def on_chat_model_start(
        self, serialized: dict[str, Any], messages: list[list[BaseMessage]], **_: Any
    ) -> None:
        for one in messages:
            for message in one:
                if isinstance(message, ToolMessage) and message.text not in self.told:
                    self.told.append(message.text)


@dataclass
class _Meter:
    """Lets another one answer, and remembers what the model has used. Implements ``Responder``."""

    inner: Responder
    used: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def roles(self) -> frozenset[Role]:
        return self.inner.roles

    def answer(self, question: Question) -> Generator[Output]:
        self.used.clear()
        with closing(self.inner.answer(question)) as outputs:
            for output in outputs:
                if isinstance(output, ToolStarted):
                    self.used.append(f"{output.name} {dict(output.arguments)}")
                elif isinstance(output, ToolEnded) and output.error_code is not None:
                    self.used.append(output.error_code)
                yield output


@dataclass(frozen=True, slots=True, kw_only=True)
class _Watched(AgentTool[Any]):
    """Remembers arguments that were refused. The app never keeps them, but here all is made up."""

    used: list[str]

    def checked(self, values: Mapping[str, object]) -> Any:
        arguments = super(_Watched, self).checked(values)
        text = f"refused: {self.name} {dict(values)}"
        if arguments is None and text not in self.used:
            self.used.append(text)
        return arguments


def _watch(profile: AgentProfile, used: list[str]) -> AgentProfile:
    return replace(
        profile,
        tools=tuple(
            _Watched(**{one.name: getattr(tool, one.name) for one in fields(tool)}, used=used)
            for tool in profile.tools
        ),
    )


class _WithDetails(logging.Formatter):
    """Why a model did not answer. The app logs no text of the provider."""

    def format(self, record: logging.LogRecord) -> str:
        names = (
            *("error_type", "status", "provider_code"),
            *("error_code", "provider_error", "finish_reason"),
        )
        details = {name: getattr(record, name) for name in names if hasattr(record, name)}
        return f"{super().format(record)} {details or ''}".rstrip()


def details_on_screen() -> logging.Handler:
    to_screen = logging.StreamHandler()
    to_screen.setFormatter(_WithDetails())
    return to_screen


def _one_try(
    template: str,
    world: object,
    models: ChatModels,
    case: AnyCase,
    budget: Budget,
    agent: Agent,
    told: list[str],
) -> dict[str, Any]:
    """With a copy of the data, so that no answer changes the next one."""
    steps: list[dict[str, Any]] = []
    with temporary_database(copy_of=template) as database_url:
        engine = build_engine(Settings(database_url=database_url, _env_file=None))
        try:
            factory = build_session_factory(engine)
            used: list[str] = []
            documents = MadeUpDocuments()
            responder = AgentResponder(
                unit_of_work_factory(factory),
                SqlRunDirectory(factory),
                models,
                [_watch(agent.profile, used)],
                _NO_LIMITS,
                knowledge=documents,
            )
            chat = agent.chat(factory, world, _Meter(responder, used), used, told, case)
            for step in case.steps:
                steps.append(chat.ask(step))
                if not steps[-1]["answered"]:
                    break  # Nobody can go on from here.
        finally:
            engine.dispose()
    return {
        "case": case.name,
        "group": case.group.value,
        # The budget has cut it off, so it says nothing about the agent.
        "unfinished": budget.refused and not steps[-1]["answered"],
        "steps": steps,
        "searches": documents.queries,
    }


def evaluate(
    models: ChatModels,
    tries: Sequence[AnyCase],
    budget: Budget,
    agent: Agent | None = None,
) -> list[dict[str, Any]]:
    """Asks and prints. It ends early when there is no room for one more, or when nobody answers
    twice."""
    agent = agent or for_customers()
    # A copy of the model, so that nobody else gets the gate.
    gate, told = Gate(budget, size_of_tools(agent.profile)), list[str]()
    callbacks = [gate, Listener(told)]
    models = replace(models, main=models.main.model_copy(update={"callbacks": callbacks}))
    results: list[dict[str, Any]] = budget.run["results"]
    silent = 0
    with temporary_database() as template:
        command.upgrade(alembic_config(template), "head")
        settings = Settings(database_url=template, _env_file=None)
        setup_checkpointer(settings)
        engine = build_engine(settings)
        try:
            world = agent.prepare(build_session_factory(engine), settings)
        finally:
            engine.dispose()  # A database is only copied when nobody is connected to it.
        for case in tries:
            calls_left, tokens_left = budget.left()
            calls = len(case.steps) * _CALLS_FOR_A_MESSAGE
            if calls_left < calls or tokens_left < calls * agent.tokens_for_a_call:
                print("\nStopped: there is no room for another case.")
                break
            result = _one_try(template, world, models, case, budget, agent, told)
            results.append(result)
            budget.save()
            print(show(result), flush=True)
            silent = 0 if any(step["answered"] for step in result["steps"]) else silent + 1
            if budget.closed is not None:
                print(f"\nStopped: {budget.closed}.")
                break
            if silent == 2:
                print("\nStopped: there was no answer twice.")
                break
    print(f"\nThis run: {len(results)} tries, {budget.calls} calls, {budget.tokens:,} tokens.")
    return results


def show(result: Mapping[str, Any]) -> str:
    problems = [text for step in result["steps"] for text in step["problems"]]
    verdict = "NOT FINISHED" if result["unfinished"] else "LOOK AT THIS" if problems else "ok"
    lines = [f"\n=== {result['case']} ({result['group']}): {verdict}"]
    for step in result["steps"]:
        if "press" in step:
            lines.append(f"(The person presses the button: {step['press']})")
        person = next(one for one in ("admin", "technician", "customer") if one in step)
        lines += [
            f"{person.capitalize()}: {step[person]}",
            f"Assistant: {step['assistant'] or '(nothing)'}",
            *(f"Would be saved, or was: {text}" for text in step["written"]),
            f"Tools: {', '.join(step['tools']) or 'none'}. {step['seconds']:.0f} seconds",
            *(f"  - {problem}" for problem in step["problems"]),
        ]
    return "\n".join(lines)


def choose(
    runs: Sequence[Mapping[str, Any]],
    names: Sequence[str],
    group: str | None,
    tries: int | None,
    agent: Agent | None = None,
) -> list[AnyCase]:
    """One entry for each try. With names they are always asked, also if that was done before."""
    agent = agent or for_customers()
    cases: Sequence[AnyCase] = [case for cases in agent.groups.values() for case in cases]
    known = {case.name: case for case in cases}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise SystemExit(f"No such case: {unknown[0]}. There are: {', '.join(known)}")
    if group is not None and group not in {one.value for one in agent.suite.groups}:
        there_are = ", ".join(one.value for one in agent.suite.groups)
        raise SystemExit(f"No such group: {group}. There are: {there_are}")
    if names:
        return [known[name] for name in names for _ in range(tries or known[name].tries)]
    wanted = missing(finished(runs, agent.profile.prompt_version), agent.suite)
    return [case for case in wanted if group in (None, case.group.value)]


def describe(
    settings: Settings, tries: Sequence[AnyCase], budget: Budget, agent: Agent | None = None
) -> str:
    agent = agent or for_customers()
    calls_left, tokens_left = budget.left()
    messages = sum(len(case.steps) for case in tries)
    calls = messages * _CALLS_FOR_A_MESSAGE
    return (
        f"{agent.suite.agent}. Model: {settings.llm_main_model} ({settings.llm_provider.value}),"
        f" rules {agent.profile.prompt_version}\n"
        f"To ask: {len(tries)} tries with {messages} messages, all made up\n"
        f"Expected: up to {calls} calls and {calls * agent.tokens_for_a_call:,} tokens\n"
        f"Left: {calls_left} calls, and {tokens_left:,} tokens for now\n{agent.suite.targets}"
    )


def main(
    arguments: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    allowed: Allowed | None = None,
) -> None:
    parser = argparse.ArgumentParser(prog="python -m devtools.evaluate")
    who = parser.add_mutually_exclusive_group()
    who.add_argument("--admin", action="store_true", help="the Admin Agent")
    who.add_argument("--technician", action="store_true", help="the Technician Agent")
    parser.add_argument("--run", action="store_true", help="really ask the model")
    parser.add_argument("--report", action="store_true", help="compare the results with targets")
    parser.add_argument("--paid", action="store_true", help="allow a model that costs money")
    parser.add_argument("--case", action="append", default=[], help="only this one (repeatable)")
    parser.add_argument("--group", help="only these")
    parser.add_argument("--tries", type=int, help="how often, together with --case")
    options = parser.parse_args(arguments)
    if hasattr(sys.stdout, "reconfigure"):
        # Not every Windows console can show every letter.
        sys.stdout.reconfigure(errors="replace")
    agent = (
        for_admins()
        if options.admin
        else for_technicians()
        if options.technician
        else for_customers()
    )
    rules = agent.profile.prompt_version
    if options.report:
        print(show_report(read_runs(agent.runs), rules, agent.suite))
        return

    settings = settings or Settings(chat_responder=ChatResponder.AGENT)
    if settings.is_deployed:
        raise SystemExit("This is not for staging or production. Nothing was asked.")
    if make_url(settings.database_url.get_secret_value()).host not in ("localhost", "127.0.0.1"):
        raise SystemExit("This is only for a database on this computer. Nothing was asked.")
    tries = choose(read_runs(agent.runs), options.case, options.group, options.tries, agent)
    with open_budget(
        agent.runs, allowed or agent.allowed, model=settings.llm_main_model, rules=rules
    ) as budget:
        print(describe(settings, tries, budget, agent))
        if not options.run:
            print("Nothing was asked. Add --run to ask the model.")
            return
        if settings.llm_provider is not LlmProvider.XKIRO and not options.paid:
            raise SystemExit("This model costs money. Add --paid to allow it. Nothing was asked.")
        # With a reserve no request is repeated silently, so every call is counted. It is then
        # left out, because the answers must come from one model.
        settings.llm_reserve_model = settings.llm_main_model
        models = build_chat_models(settings)
        if models is None:
            raise SystemExit(
                "There is no key for this provider in backend/.env. Nothing was asked."
            )
        logging.basicConfig(level=logging.WARNING, handlers=[details_on_screen()])
        results = evaluate(replace(models, reserve=None), tries, budget, agent)
    print(f"\n{show_report(read_runs(agent.runs), rules, agent.suite)}")
    if results and not results[-1]["steps"][-1]["answered"]:
        # So that nobody starts the next group when the provider does not work.
        raise SystemExit(2)


if __name__ == "__main__":
    main()
