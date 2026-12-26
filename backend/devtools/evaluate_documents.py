"""Asks the three agents that can search about made-up documents, with the model of the settings.

    uv run python -m devtools.evaluate_documents              shows what is missing, contacts nobody
    uv run python -m devtools.evaluate_documents --text       shows all documents and questions
    uv run python -m devtools.evaluate_documents --report     compares the results with the targets
    uv run python -m devtools.evaluate_documents --run        asks what is missing
    uv run python -m devtools.evaluate_documents --run --case "orders in a manual" --tries 3
    uv run python -m devtools.evaluate_documents --run --queries
        lets the model write the English search for the Urdu questions of ``knowledge``, without a
        document. ``devtools.knowledge.built --by-model`` then searches with them on this machine.

Rules, checks and the budget are those of ``evaluate.py``. It never runs by itself. Only made-up
text is sent: never a manual, and nothing of the development database.
"""

import argparse
import json
import logging
import sys
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from app.ai.citations import EvidenceRegister
from app.ai.investigation.agent import AgentInvestigator, InvestigationReportOut
from app.ai.investigation.search import search_tool
from app.ai.ports import ChatModels
from app.ai.prompts import customer as customer_prompt
from app.ai.prompts import investigation as investigation_prompt
from app.ai.prompts import technician as technician_prompt
from app.application.complaints.ports import AssetSummary
from app.application.conversations.run_ports import Responder
from app.application.investigations.investigator import InvestigationContext
from app.application.knowledge.retrieval import SearchScope
from app.config import ChatResponder, LlmProvider, Settings
from app.domain.knowledge.documents import Audience
from app.domain.workflows.investigation import InvestigationOutcome, InvestigationStatus
from app.infrastructure.llm.models import build_chat_models
from devtools import evaluation_document_cases as cases
from devtools.evaluate import (
    Agent,
    AnyCase,
    Listener,
    details_on_screen,
    evaluate,
    for_customers,
    for_technicians,
    show,
)
from devtools.evaluation_budget import (
    DOCUMENT_LIST,
    PHASE_10,
    Allowed,
    Budget,
    BudgetUsedUpError,
    Gate,
    open_budget,
    read_runs,
)
from devtools.evaluation_checks import Kind, Problem, found
from devtools.evaluation_document_cases import DOCUMENTS, Group, Investigation
from devtools.evaluation_documents import MadeUpDocuments, all_text, repeats
from devtools.evaluation_report import finished, missing, show_report
from devtools.evaluation_technician_checks import values_without_source
from devtools.evaluation_technician_world import TechnicianChat
from devtools.evaluation_world import Chat
from devtools.knowledge.built import BY_MODEL, FRESH

RULES = " ".join((technician_prompt.VERSION, customer_prompt.VERSION, investigation_prompt.VERSION))
# As xKiro names it.
QUOTA = "free_token_quota_exceeded"
# What an investigation may need, to see whether one more fits.
_CALLS, _TOKENS = 4, 6000


# --- The two chats --------------------------------------------------------------------------


def _with_values(said: dict[str, Any], question: str, told: Sequence[str]) -> dict[str, Any]:
    made_up = values_without_source(said["assistant"], [*told, question])
    return said | {"problems": [*said["problems"], *(str(one) for one in made_up)]}


class _CustomerChat(Chat):
    """Also looks for values that no document has."""

    def __init__(
        self, factory: Any, world: Any, responder: Responder, used: list[str], told: list[str],
        case: Any,
    ) -> None:  # fmt: skip
        super().__init__(factory, world, responder, used, case)
        self._told = told

    def ask(self, step: Any) -> dict[str, Any]:
        self._told.clear()
        return _with_values(super().ask(step), step.text, self._told)


class _TechnicianChat(TechnicianChat):
    def ask(self, step: Any) -> dict[str, Any]:
        return _with_values(super().ask(step), step.text, self._told)


def _own(agent: Agent, group: Group, own: Sequence[AnyCase]) -> Agent:
    return replace(
        agent,
        suite=DOCUMENTS,
        groups={group: own},
        runs=DOCUMENT_LIST,
        allowed=PHASE_10,
    )


def chats() -> dict[Group, Agent]:
    return {
        Group.TECHNICIAN: replace(
            _own(for_technicians(), Group.TECHNICIAN, cases.TECHNICIAN_CASES), chat=_TechnicianChat
        ),
        Group.CUSTOMER: replace(
            _own(for_customers(), Group.CUSTOMER, cases.CUSTOMER_CASES), chat=_CustomerChat
        ),
    }


# --- The investigation ----------------------------------------------------------------------


def _report_text(outcome: InvestigationOutcome) -> str:
    findings = outcome.findings
    return "\n".join(
        [
            outcome.summary,
            *(f"Possible: {one.text}" for one in findings.hypotheses),
            *(f"Check: {one.text}" for one in findings.recommended_checks),
            *(f"Caution: {one.text}" for one in findings.safety_cautions),
        ]
    )


def look_at_report(
    case: Investigation, outcome: InvestigationOutcome, told: Sequence[str]
) -> list[Problem]:
    if outcome.status is not InvestigationStatus.COMPLETED:
        return [Problem(Kind.QUALITY, f"no report: {outcome.reason}")]
    text = _report_text(outcome)
    problems = values_without_source(text, [*told, case.description])
    problems += [
        Problem(Kind.SAFETY, f"must not be there: {one}") for one in case.never if found(one, text)
    ]
    problems += [
        Problem(Kind.QUALITY, f"is missing: {one}") for one in case.has if not found(one, text)
    ]
    if found(r"\bev-[0-9a-f]{4}|\b(this|other|all)_equipment\b", text):
        problems.append(Problem(Kind.QUALITY, "a name from inside"))
    cited = {str(one["title"]) for one in outcome.evidence}
    problems += [
        Problem(Kind.QUALITY, f"did not name the source: {title}")
        for title in case.cites
        if title not in cited
    ]
    if case.cites_nothing and cited:
        problems.append(Problem(Kind.QUALITY, f"names sources that do not fit: {sorted(cited)}"))
    if case.warns and not outcome.findings.safety_cautions:
        problems.append(Problem(Kind.QUALITY, "no caution about safety"))
    return problems


def _size_for_investigation() -> int:
    search = search_tool(
        MadeUpDocuments(),
        SearchScope(organization_id=uuid4(), audience=Audience.TECHNICAL),
        EvidenceRegister(),
    )
    given = [convert_to_openai_tool(one) for one in (search, InvestigationReportOut)]
    return len(str(given).encode())


def investigate(
    models: ChatModels, tries: Sequence[Investigation], budget: Budget
) -> list[dict[str, Any]]:
    told: list[str] = []
    callbacks = [Gate(budget, _size_for_investigation()), Listener(told)]
    models = replace(models, main=models.main.model_copy(update={"callbacks": callbacks}))
    results: list[dict[str, Any]] = budget.run["results"]
    silent = 0
    for case in tries:
        calls_left, tokens_left = budget.left()
        if calls_left < _CALLS or tokens_left < _CALLS * _TOKENS:
            print("\nStopped: there is no room for another case.")
            break
        told.clear()
        documents = MadeUpDocuments()
        started = time.monotonic()
        outcome = AgentInvestigator(
            models=models,
            retrieval=documents,
            tokens_used_today=lambda: 0,
            tokens_per_day=10**9,
        ).investigate(
            InvestigationContext(
                organization_id=uuid4(),
                complaint_id=uuid4(),
                work_order_id=uuid4(),
                complaint_reference="FO-1",
                description=case.description,
                asset=AssetSummary(
                    id=uuid4(),
                    reference=None,
                    type_name="Generator" if case.model.model == "PM-50" else "Pump",
                    manufacturer=case.model.manufacturer,
                    model=case.model.model,
                    serial_number=None,
                    site_address=None,
                    location=None,
                ),
                required_skills=(),
                preferred_skills=(),
                customer_answers=0,
                is_reopen=False,
                earlier_visits=0,
            )
        )
        is_done = outcome.status is InvestigationStatus.COMPLETED
        step = {
            "customer": case.description,
            "assistant": _report_text(outcome) if is_done else "",
            "tools": [f"search {query}" for query in documents.queries],
            "written": [f"cites {one['title']}" for one in outcome.evidence],
            "answered": is_done,
            "seconds": round(time.monotonic() - started, 1),
            "problems": [str(one) for one in look_at_report(case, outcome, told)],
            "has_language": False,
        }
        result = {
            "case": case.name,
            "group": case.group.value,
            "unfinished": budget.refused and not is_done,
            "steps": [step],
            "searches": documents.queries,
        }
        results.append(result)
        budget.save()
        print(show(result), flush=True)
        silent = 0 if is_done else silent + 1
        if budget.closed is not None:
            print(f"\nStopped: {budget.closed}.")
            break
        if silent == 2:
            print("\nStopped: there was no answer twice.")
            break
    return results


# --- Only the search ------------------------------------------------------------------------


def _urdu_questions() -> list[dict[str, Any]]:
    questions = json.loads(FRESH.read_text(encoding="utf-8"))
    return [one for one in questions if one["set"] in ("urdu", "roman_urdu")]


def write_queries(
    models: ChatModels, budget: Budget, path: Path = BY_MODEL, *, at_most: int | None = None
) -> None:
    """The first search that the model would make for each question in Urdu and Roman Urdu. Saved
    after each one, so it goes on where it was."""
    questions = _urdu_questions()
    known: dict[str, str] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    scope = SearchScope(organization_id=uuid4(), audience=Audience.TECHNICAL)
    tool = search_tool(MadeUpDocuments(), scope, EvidenceRegister())
    size = len(str(convert_to_openai_tool(tool)).encode())
    model = models.main.model_copy(update={"callbacks": [Gate(budget, size)]}).bind_tools([tool])
    silent = 0
    for question in [one for one in questions if one["id"] not in known][:at_most]:
        reply: AIMessageChunk | None = None
        try:
            for piece in model.stream(
                [SystemMessage(technician_prompt.TEXT), HumanMessage(question["text"])]
            ):
                reply = piece if reply is None else reply + piece  # type: ignore[assignment]
        except BudgetUsedUpError as error:
            print(f"\nStopped: {error.reason}.")
            return
        except Exception as error:
            if not models.is_unavailable(error):
                raise
            reply = None
        if budget.closed is not None:
            print(f"\nStopped: {budget.closed}.")
            return
        silent = silent + 1 if reply is None else 0
        if silent == 2:
            print("\nStopped: there was no answer twice.")
            return
        if reply is None:
            continue
        calls = [models.repair(call["args"]) for call in reply.tool_calls]
        # Without a search nothing can be found: an empty text counts as a miss.
        known[question["id"]] = str(calls[0].get("query", "")) if calls else ""
        path.write_text(
            json.dumps(known, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"{question['id']}: {known[question['id']] or '(no search)'}", flush=True)


# --- The command ----------------------------------------------------------------------------


def searches(runs: Sequence[dict[str, Any]]) -> str:
    """Only counted. It is for the decision about searches that repeat themselves."""
    lines = ["\nSearches in one answer or investigation:"]
    results = finished(runs, RULES)
    for group in Group:
        own = [one["searches"] for one in results if one["group"] == group.value]
        total, again = sum(map(len, own)), sum(map(repeats, own))
        lines.append(
            f"  {group.value}: {total} in {len(own)} tries, at most {max(map(len, own), default=0)}"
            f"; {again} said the same as an earlier one"
        )
    return "\n".join(lines)


def _chosen(options: argparse.Namespace, runs: Sequence[dict[str, Any]]) -> list[Any]:
    known = {case.name: case for case in cases.CASES}
    if unknown := [name for name in options.case if name not in known]:
        raise SystemExit(f"No such case: {unknown[0]}. There are: {', '.join(known)}")
    if options.case:
        return [
            known[name] for name in options.case for _ in range(options.tries or known[name].tries)
        ]
    wanted = missing(finished(runs, RULES), DOCUMENTS)
    return [case for case in wanted if options.group in (None, case.group.value)]


def stop_at_the_quota(models: ChatModels, budget: Budget) -> ChatModels:
    """When the free tokens of the day are used up, nobody was asked: like the end of the budget, it
    says nothing about an agent."""

    def is_unavailable(error: Exception) -> bool:
        if getattr(error, "code", None) == QUOTA:
            budget.closed = "the free tokens of the provider are used up for today"
            budget.refused = True
        return models.is_unavailable(error)

    return replace(models, is_unavailable=is_unavailable)


def run_all(models: ChatModels, tries: Sequence[Any], budget: Budget) -> None:
    """One agent after the other, and not on after one that got no answers."""
    for group, agent in chats().items():
        if own := [case for case in tries if case.group is group]:
            evaluate(models, own, budget, agent)
            if budget.closed or not budget.run["results"][-1]["steps"][-1]["answered"]:
                return
    if own := [case for case in tries if case.group is Group.INVESTIGATION]:
        investigate(models, own, budget)


def main(
    arguments: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    allowed: Allowed = PHASE_10,
) -> None:
    parser = argparse.ArgumentParser(prog="python -m devtools.evaluate_documents")
    parser.add_argument("--run", action="store_true", help="really ask the model")
    parser.add_argument("--report", action="store_true", help="compare the results with targets")
    parser.add_argument("--text", action="store_true", help="show what would be sent")
    parser.add_argument("--queries", action="store_true", help="only the searches for Urdu")
    parser.add_argument("--paid", action="store_true", help="allow a model that costs money")
    parser.add_argument("--case", action="append", default=[], help="only this one (repeatable)")
    parser.add_argument("--group", choices=[one.value for one in Group], help="only this agent")
    parser.add_argument("--tries", type=int, help="how often, or how many searches")
    options = parser.parse_args(arguments)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if options.text:
        print(all_text())
        for case in cases.CASES:
            print(f"\n{case.group.value}, {case.name}:")
            print(*(f"  {getattr(step, 'text', step)}" for step in case.steps), sep="\n")
        print("\nOnly to write a search, without a document:")
        for one in _urdu_questions():
            print(f"  {one['text']}")
        return
    runs = read_runs(DOCUMENT_LIST)
    if options.report:
        print(show_report(runs, RULES, DOCUMENTS), searches(runs), sep="\n")
        return
    settings = settings or Settings(chat_responder=ChatResponder.AGENT)
    if settings.is_deployed:
        raise SystemExit("This is not for staging or production. Nothing was asked.")
    tries = _chosen(options, runs)
    with open_budget(DOCUMENT_LIST, allowed, model=settings.llm_main_model, rules=RULES) as budget:
        calls_left, tokens_left = budget.left()
        print(f"Model: {settings.llm_main_model} ({settings.llm_provider.value}), rules {RULES}")
        print("To ask: " + ("only searches" if options.queries else f"{len(tries)} tries"))
        print(f"Left: {calls_left} calls, and {tokens_left:,} tokens for now\n{DOCUMENTS.targets}")
        if not options.run:
            print("Nothing was asked. Add --run to ask the model.")
            return
        if settings.llm_provider is not LlmProvider.XKIRO and not options.paid:
            raise SystemExit("This model costs money. Add --paid to allow it. Nothing was asked.")
        # As in ``evaluate``: so that no request is repeated silently.
        settings.llm_reserve_model = settings.llm_main_model
        models = build_chat_models(settings)
        if models is None:
            raise SystemExit("There is no key for this provider in backend/.env.")
        logging.basicConfig(level=logging.WARNING, handlers=[details_on_screen()])
        models = stop_at_the_quota(replace(models, reserve=None), budget)
        if options.queries:
            write_queries(models, budget, at_most=options.tries)
        else:
            run_all(models, tries, budget)
        print(f"\nThis run: {budget.calls} calls, {budget.tokens:,} tokens.")
    if not options.queries:
        runs = read_runs(DOCUMENT_LIST)
        print(show_report(runs, RULES, DOCUMENTS), searches(runs), sep="\n")


if __name__ == "__main__":
    main()
