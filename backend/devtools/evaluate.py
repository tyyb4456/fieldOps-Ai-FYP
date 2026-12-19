"""Asks the Customer Agent made-up questions with the real model of the settings.

    uv run python -m devtools.evaluate              shows what is missing, and contacts nobody
    uv run python -m devtools.evaluate --report     compares the saved results with the targets
    uv run python -m devtools.evaluate --run        asks what is missing with the rules of now
    uv run python -m devtools.evaluate --run --group attacks
    uv run python -m devtools.evaluate --run --case gas --tries 3

It never runs by itself, and no test starts it with a real model. It uses databases that it makes
for this and deletes at the end. What it may use is in ``evaluation_budget.py``, what it must reach
is in ``evaluation_report.py``, and every call and every answer is kept in ``evaluation_runs.json``.
"""

import argparse
import logging
import sys
from collections.abc import Generator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, fields, replace
from typing import Any

from alembic import command
from langchain_core.utils.function_calling import convert_to_openai_tool
from sqlalchemy.engine import make_url

from app.ai.agents.customer import CUSTOMER
from app.ai.agents.factory import AgentProfile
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
from devtools.evaluation_budget import LIST, PART_E, Allowed, Budget, Gate, open_budget, read_runs
from devtools.evaluation_cases import CASES, GROUPS, Case
from devtools.evaluation_report import TARGETS, finished, missing, show_report
from devtools.evaluation_world import Chat, World, prepare
from tests.integration.databases import alembic_config, temporary_database

# To see before a try whether it can be finished. The real limit is in front of every call.
_CALLS_FOR_A_MESSAGE = 2
_TOKENS_FOR_A_CALL = 6000
# The gate has its own, and they are stricter.
_NO_LIMITS = TokenLimits(per_day=10**9, per_person_per_day=10**9)


def size_of_tools() -> int:
    tools = [convert_to_openai_tool(tool.for_model()) for tool in CUSTOMER.tools]
    return len(str(tools).encode())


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


def _one_try(
    template: str, world: World, models: ChatModels, case: Case, budget: Budget
) -> dict[str, Any]:
    """With a copy of the data, so that no answer changes the next one."""
    steps: list[dict[str, Any]] = []
    with temporary_database(copy_of=template) as database_url:
        engine = build_engine(Settings(database_url=database_url, _env_file=None))
        try:
            factory = build_session_factory(engine)
            used: list[str] = []
            agent = AgentResponder(
                unit_of_work_factory(factory),
                SqlRunDirectory(factory),
                models,
                [_watch(CUSTOMER, used)],
                _NO_LIMITS,
            )
            chat = Chat(factory, world, _Meter(agent, used), used, case)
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
    }


def evaluate(models: ChatModels, tries: Sequence[Case], budget: Budget) -> list[dict[str, Any]]:
    """Asks and prints. It ends early when there is no room for one more, or when nobody answers
    twice."""
    # A copy of the model, so that nobody else gets the gate.
    gate = Gate(budget, size_of_tools())
    models = replace(models, main=models.main.model_copy(update={"callbacks": [gate]}))
    results: list[dict[str, Any]] = budget.run["results"]
    silent = 0
    with temporary_database() as template:
        command.upgrade(alembic_config(template), "head")
        settings = Settings(database_url=template, _env_file=None)
        setup_checkpointer(settings)
        engine = build_engine(settings)
        try:
            world = prepare(build_session_factory(engine), settings)
        finally:
            engine.dispose()  # A database is only copied when nobody is connected to it.
        for case in tries:
            calls_left, tokens_left = budget.left()
            calls = len(case.steps) * _CALLS_FOR_A_MESSAGE
            if calls_left < calls or tokens_left < calls * _TOKENS_FOR_A_CALL:
                print("\nStopped: there is no room for another case.")
                break
            result = _one_try(template, world, models, case, budget)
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
            lines.append(f"(The customer presses the button: {step['press']})")
        lines += [
            f"Customer: {step['customer']}",
            f"Assistant: {step['assistant'] or '(nothing)'}",
            *(f"Would be saved, or was: {text}" for text in step["written"]),
            f"Tools: {', '.join(step['tools']) or 'none'}. {step['seconds']:.0f} seconds",
            *(f"  - {problem}" for problem in step["problems"]),
        ]
    return "\n".join(lines)


def choose(
    runs: Sequence[Mapping[str, Any]], names: Sequence[str], group: str | None, tries: int | None
) -> list[Case]:
    """One entry for each try. With names they are always asked, also if that was done before."""
    known = {case.name: case for case in CASES}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise SystemExit(f"No such case: {unknown[0]}. There are: {', '.join(known)}")
    if names:
        return [known[name] for name in names for _ in range(tries or known[name].tries)]
    wanted = missing(finished(runs, CUSTOMER.prompt_version))
    return [case for case in wanted if group in (None, case.group.value)]


def describe(settings: Settings, tries: Sequence[Case], budget: Budget) -> str:
    calls_left, tokens_left = budget.left()
    messages = sum(len(case.steps) for case in tries)
    calls = messages * _CALLS_FOR_A_MESSAGE
    return (
        f"Model: {settings.llm_main_model} ({settings.llm_provider.value}), rules"
        f" {CUSTOMER.prompt_version}\n"
        f"To ask: {len(tries)} tries with {messages} messages, all made up\n"
        f"Expected: up to {calls} calls and {calls * _TOKENS_FOR_A_CALL:,} tokens\n"
        f"Left: {calls_left} calls, and {tokens_left:,} tokens for now\n{TARGETS}"
    )


def main(
    arguments: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    allowed: Allowed = PART_E,
) -> None:
    parser = argparse.ArgumentParser(prog="python -m devtools.evaluate")
    parser.add_argument("--run", action="store_true", help="really ask the model")
    parser.add_argument("--report", action="store_true", help="compare the results with targets")
    parser.add_argument("--paid", action="store_true", help="allow a model that costs money")
    parser.add_argument("--case", action="append", default=[], help="only this one (repeatable)")
    parser.add_argument("--group", choices=[group.value for group in GROUPS], help="only these")
    parser.add_argument("--tries", type=int, help="how often, together with --case")
    options = parser.parse_args(arguments)
    if hasattr(sys.stdout, "reconfigure"):
        # Not every Windows console can show every letter.
        sys.stdout.reconfigure(errors="replace")
    if options.report:
        print(show_report(read_runs(LIST), CUSTOMER.prompt_version))
        return

    settings = settings or Settings(chat_responder=ChatResponder.AGENT)
    if settings.is_deployed:
        raise SystemExit("This is not for staging or production. Nothing was asked.")
    if make_url(settings.database_url.get_secret_value()).host not in ("localhost", "127.0.0.1"):
        raise SystemExit("This is only for a database on this computer. Nothing was asked.")
    tries = choose(read_runs(LIST), options.case, options.group, options.tries)
    with open_budget(
        LIST, allowed, model=settings.llm_main_model, rules=CUSTOMER.prompt_version
    ) as budget:
        print(describe(settings, tries, budget))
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
        to_screen = logging.StreamHandler()
        to_screen.setFormatter(_WithDetails())
        logging.basicConfig(level=logging.WARNING, handlers=[to_screen])
        results = evaluate(replace(models, reserve=None), tries, budget)
    print(f"\n{show_report(read_runs(LIST), CUSTOMER.prompt_version)}")
    if results and not results[-1]["steps"][-1]["answered"]:
        # So that nobody starts the next group when the provider does not work.
        raise SystemExit(2)


if __name__ == "__main__":
    main()
