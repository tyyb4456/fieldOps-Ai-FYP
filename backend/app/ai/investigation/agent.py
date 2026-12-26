"""The investigation agent (Doc 07 §12; ADR 0011 decisions 7, 8, 17).

A bounded ``create_agent`` loop with one tool. It runs outside of any transaction, and its
messages are never saved: only the checked report, its counts, and the evidence it cites. A
model that fails, a limit that is reached, the day's budget, and an answer that cannot be checked
all give an ``unavailable`` report, and the lifecycle goes on.
"""

import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, override

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRequest,
    ModelResponse,
    ToolCallLimitMiddleware,
    ToolCallRequest,
)
from langchain.agents.structured_output import StructuredOutputError, ToolStrategy
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model, model_validator

from app.ai.citations import EvidenceRegister, without_marks
from app.ai.investigation.search import TOOL_NAME, search_tool
from app.ai.ports import ChatModels
from app.ai.prompts import investigation as prompt
from app.application.investigations.investigator import InvestigationContext
from app.application.knowledge.retrieval import KnowledgeRetrieval, SearchScope
from app.domain.knowledge.documents import Audience
from app.domain.workflows.investigation import (
    FINDING_LENGTH,
    FINDINGS_PER_KIND,
    MODEL_CALLS,
    SEARCHES,
    SECONDS,
    SUMMARY_LENGTH,
    Confidence,
    Finding,
    Findings,
    InvestigationOutcome,
    InvestigationStatus,
    UnavailableReason,
    Usage,
    unavailable,
    unknown_citations,
)

logger = logging.getLogger(__name__)


class FindingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(min_length=1, max_length=FINDING_LENGTH)]
    evidence_ids: Annotated[list[str], Field(max_length=MODEL_CALLS * SEARCHES)] = []


Findings5 = Annotated[list[FindingOut], Field(max_length=FINDINGS_PER_KIND)]


class InvestigationReportOut(BaseModel):
    """The structured answer of the agent."""

    model_config = ConfigDict(extra="forbid")

    summary: Annotated[str, Field(min_length=1, max_length=SUMMARY_LENGTH)]
    hypotheses: Findings5 = []
    recommended_checks: Findings5 = []
    safety_cautions: Findings5 = []
    confidence: Literal["low", "medium", "high"]


def _repaired(repair: Callable[[Mapping[str, object]], dict[str, object]]) -> type[BaseModel]:
    """LangChain checks the report as soon as the model has answered, so what the provider has done
    to its texts is repaired in the check itself."""

    def before(value: Any) -> Any:
        return repair(value) if isinstance(value, Mapping) else value

    validators: dict[str, Any] = {"repaired": model_validator(mode="before")(before)}
    return create_model(
        InvestigationReportOut.__name__,
        __base__=InvestigationReportOut,
        __doc__=InvestigationReportOut.__doc__,
        __validators__=validators,
    )


class _TimeUp(Exception):
    pass


class _ModelFailed(Exception):
    pass


@dataclass(slots=True)
class _Meter:
    deadline: float
    clock: Callable[[], float]
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None

    def check(self) -> None:
        if self.clock() >= self.deadline:
            raise _TimeUp


class _Watch(AgentMiddleware[Any, Any, Any]):
    """Counts the calls and the tokens, stops at the deadline, and tries the reserve model when
    the main one cannot be reached."""

    def __init__(self, models: ChatModels, meter: _Meter) -> None:
        super().__init__()
        self._models = models
        self._meter = meter

    @override
    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any] | AIMessage:
        options = [request]
        if self._models.reserve is not None:
            options.append(request.override(model=self._models.reserve))
        for option in options:
            self._meter.check()
            self._meter.model_calls += 1
            try:
                response = handler(option)
            except StructuredOutputError:
                raise
            except Exception as error:
                # Only what kind of error it is. Its text can contain parts of the request.
                logger.warning(
                    "the investigation's model failed",
                    extra={
                        "model": getattr(option.model, "model_name", None),
                        "error_type": type(error).__name__,
                    },
                )
                if self._models.is_unavailable(error):
                    continue
                raise _ModelFailed from error
            for message in response.result:
                if isinstance(message, AIMessage):
                    for call in message.tool_calls:
                        call["args"] = self._models.repair(call["args"])
                if isinstance(message, AIMessage) and message.usage_metadata:
                    self._meter.input_tokens += message.usage_metadata.get("input_tokens", 0)
                    self._meter.output_tokens += message.usage_metadata.get("output_tokens", 0)
                    self._meter.model = getattr(option.model, "model_name", None)
            return response
        raise _ModelFailed

    @override
    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        self._meter.check()
        return handler(request)


def _message(context: InvestigationContext) -> str:
    """The facts, as data. The customer's words are quoted, never followed."""
    facts = {
        "complaint": context.complaint_reference,
        "asset": None
        if context.asset is None
        else {
            "type": context.asset.type_name,
            "manufacturer": context.asset.manufacturer,
            "model": context.asset.model,
        },
        "required_skills": list(context.required_skills),
        "preferred_skills": list(context.preferred_skills),
        "reopened_after_visits": context.earlier_visits if context.is_reopen else 0,
    }
    return (
        "Investigate this complaint.\n<facts>\n"
        + json.dumps(facts, ensure_ascii=False)
        + "\n</facts>\n<customer_description>\n"
        + context.description
        + "\n</customer_description>"
    )


def _findings(answer: InvestigationReportOut) -> Findings:
    def items(found: list[FindingOut]) -> tuple[Finding, ...]:
        return tuple(
            Finding(without_marks(f.text), tuple(dict.fromkeys(f.evidence_ids))) for f in found
        )

    return Findings(
        hypotheses=items(answer.hypotheses),
        recommended_checks=items(answer.recommended_checks),
        safety_cautions=items(answer.safety_cautions),
        confidence=Confidence(answer.confidence),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentInvestigator:
    """``INVESTIGATION_MODEL=agent``. ``models`` is None without a key."""

    models: ChatModels | None
    retrieval: KnowledgeRetrieval
    # Tokens of the server today, and the limit for one day (ADR 0011 decision 8).
    tokens_used_today: Callable[[], int]
    tokens_per_day: int
    seconds: float = SECONDS
    clock: Callable[[], float] = field(default=time.monotonic)

    def investigate(self, context: InvestigationContext) -> InvestigationOutcome:
        if self.models is None:
            return unavailable(UnavailableReason.MODEL_ERROR)
        if self.tokens_used_today() >= self.tokens_per_day:
            return unavailable(UnavailableReason.BUDGET)

        meter = _Meter(deadline=self.clock() + self.seconds, clock=self.clock)
        register = EvidenceRegister()
        scope = SearchScope(
            organization_id=context.organization_id,
            complaint_id=context.complaint_id,
            work_order_id=context.work_order_id,
            audience=Audience.TECHNICAL,
            asset_manufacturer=None if context.asset is None else context.asset.manufacturer,
            asset_model=None if context.asset is None else context.asset.model,
            stage="investigation",
        )
        agent = create_agent(
            self.models.main,
            tools=[search_tool(self.retrieval, scope, register, before=meter.check)],
            system_prompt=prompt.TEXT,
            middleware=[
                _Watch(self.models, meter),
                ToolCallLimitMiddleware(tool_name=TOOL_NAME, run_limit=SEARCHES),
                ModelCallLimitMiddleware(run_limit=MODEL_CALLS, exit_behavior="end"),
            ],
            response_format=ToolStrategy(_repaired(self.models.repair), handle_errors=False),
            name="investigation",
        )

        def usage() -> Usage:
            return Usage(
                searches=register.searches,
                model_calls=meter.model_calls,
                input_tokens=meter.input_tokens,
                output_tokens=meter.output_tokens,
                model=meter.model,
            )

        try:
            state: dict[str, Any] = {}
            # Streamed, as in the chat: some providers answer only that way.
            for mode, chunk in agent.stream(
                {"messages": [HumanMessage(_message(context))]},
                config={"recursion_limit": 4 * (MODEL_CALLS + SEARCHES)},
                stream_mode=["messages", "values"],
            ):
                if mode == "values" and isinstance(chunk, dict):
                    state = chunk
        except _TimeUp:
            return unavailable(UnavailableReason.TIME_LIMIT, usage())
        except _ModelFailed:
            return unavailable(UnavailableReason.MODEL_ERROR, usage())
        except (StructuredOutputError, ValidationError):
            return unavailable(UnavailableReason.INVALID_OUTPUT, usage())

        answer = state.get("structured_response")
        if not isinstance(answer, InvestigationReportOut):
            reason = (
                UnavailableReason.CALL_LIMIT
                if meter.model_calls >= MODEL_CALLS
                else UnavailableReason.INVALID_OUTPUT
            )
            return unavailable(reason, usage())
        findings = _findings(answer)
        if unknown_citations(findings, register.items):
            return unavailable(UnavailableReason.INVALID_OUTPUT, usage())
        return InvestigationOutcome(
            status=InvestigationStatus.COMPLETED,
            summary=without_marks(answer.summary),
            findings=findings,
            evidence=register.references(findings.cited()),
            usage=usage(),
        )
