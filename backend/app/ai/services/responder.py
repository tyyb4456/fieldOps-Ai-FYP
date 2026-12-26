"""Lets an agent answer a message. What it says goes out piece by piece."""

import logging
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import closing
from typing import Any, cast

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from app.ai.agents.factory import (
    Agent,
    AgentProfile,
    allowed_tools,
    build_agent,
    may_use_tools,
)
from app.ai.citations import Citations, EvidenceRegister
from app.ai.context import AnswerContext, Watch, WatchModel
from app.ai.ports import ChatModels, TokenLimits
from app.ai.services.messages import build_messages
from app.ai.services.spoken import SpokenText
from app.application.conversations.run_ports import (
    AnswerError,
    ModelCalled,
    Output,
    Question,
    RunDirectory,
    Sources,
    TextPiece,
    ToolEnded,
    ToolStarted,
)
from app.application.knowledge.retrieval import KnowledgeRetrieval, StubKnowledgeRetrieval
from app.application.knowledge.sources import Source
from app.application.ports import UnitOfWorkFactory
from app.domain.conversations.enums import RunError, ToolStatus
from app.domain.conversations.runs import TIME_LIMIT
from app.domain.organizations.enums import Role

logger = logging.getLogger(__name__)

# It ends in the middle, so it is no whole answer.
_CUT_OFF = frozenset({"length", "content_filter", "error"})


class AgentResponder:
    """Implements ``Responder``."""

    name = "agent"

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        directory: RunDirectory,
        models: ChatModels,
        profiles: Sequence[AgentProfile],
        limits: TokenLimits,
        *,
        knowledge: KnowledgeRetrieval | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._directory = directory
        self._error_as_answer = models.error_as_answer
        self._agents = {profile.role: build_agent(profile, models) for profile in profiles}
        self._limits = limits
        self._knowledge = knowledge or StubKnowledgeRetrieval()
        self._clock = clock

    @property
    def roles(self) -> frozenset[Role]:
        return frozenset(self._agents)

    def answer(self, question: Question) -> Generator[Output]:
        agent = self._agents[question.conversation.role]
        self._check_limits(question)
        watch = Watch(deadline=self._clock() + TIME_LIMIT.total_seconds(), clock=self._clock)
        context = AnswerContext(
            question=question,
            open_unit_of_work=self._open_unit_of_work,
            watch=watch,
            knowledge=self._knowledge,
        )
        steps = agent.graph.stream(
            {"messages": build_messages(agent, context)},
            context=context,
            config={"callbacks": [WatchModel(watch)]},
            stream_mode=["messages", "updates"],
        )
        with closing(cast("Generator[tuple[str, Any]]", steps)):
            try:
                yield from _outputs(
                    agent,
                    steps,
                    self._error_as_answer,
                    allowed_tools(agent.tools, context),
                    context.evidence,
                )
            finally:
                # A model that is still at work stops at its next piece.
                watch.stopped.set()

    def _check_limits(self, question: Question) -> None:
        user_id = question.actor.user_id
        if user_id is None:
            raise RuntimeError("an agent answers only a person")
        used = self._directory.tokens_today(user_id)
        if used.everybody >= self._limits.per_day or used.person >= self._limits.per_person_per_day:
            raise AnswerError(RunError.ASSISTANT_UNAVAILABLE)


def _outputs(
    agent: Agent,
    steps: Any,
    error_as_answer: str | None,
    allowed: frozenset[str],
    evidence: EvidenceRegister,
) -> Generator[Output]:
    speaking: str | None = None
    ends_line = False
    spoken, citations = SpokenText(error_as_answer), Citations(evidence)
    named: dict[Source, None] = {}
    open_calls: set[str] = set()
    results: list[object] = []

    def pieces(text: str) -> Generator[Output]:
        nonlocal ends_line
        if text:
            ends_line = text.endswith("\n")
            yield TextPiece(text)
        # After its text, so an answer that is stopped has the sources of what it has said.
        new = tuple(one for one in citations.sources() if one not in named)
        if new:
            named.update(dict.fromkeys(new))
            yield Sources(new)

    for kind, data in steps:
        if kind == "messages":
            piece = data[0]
            if isinstance(piece, AIMessageChunk) and piece.text:
                if speaking != piece.id:
                    if speaking is not None and not ends_line:
                        # It said something before it looked something up.
                        yield TextPiece("\n\n")
                    speaking, spoken = piece.id, SpokenText(error_as_answer)
                    citations = Citations(evidence)
                yield from pieces(citations.add(spoken.add(piece.text)))
            continue
        for message in _messages(data):
            if isinstance(message, AIMessage):
                yield from pieces(citations.add(spoken.rest()) + citations.rest())
                yield _called(agent, message)
                if (
                    spoken.is_error
                    or message.response_metadata.get("finish_reason") in _CUT_OFF
                    # It was told to answer in words, and uses a tool again.
                    or (message.tool_calls and not may_use_tools(results))
                ):
                    # Never the text: it can contain parts of the request.
                    logger.warning(
                        "the model gave no whole answer",
                        extra={
                            "provider_error": spoken.is_error,
                            "finish_reason": message.response_metadata.get("finish_reason"),
                        },
                    )
                    raise AnswerError(RunError.ANSWER_FAILED)
                results.append(message)
                for output in _started(agent, message, allowed):
                    open_calls.add(output.call_id)
                    yield output
            elif isinstance(message, ToolMessage):
                results.append(message)
                if message.tool_call_id in open_calls:
                    open_calls.remove(message.tool_call_id)
                    yield _ended(message)
    if evidence.items and not named:
        yield Sources()


def _messages(update: Mapping[str, Any]) -> list[object]:
    """What the steps of the agent have added."""
    return [
        message for change in update.values() if change for message in change.get("messages", ())
    ]


def _called(agent: Agent, message: AIMessage) -> ModelCalled:
    usage = message.usage_metadata
    return ModelCalled(
        model=str(message.response_metadata.get("model_name") or "unknown"),
        prompt_version=agent.profile.prompt_version,
        input_tokens=usage["input_tokens"] if usage else 0,
        output_tokens=usage["output_tokens"] if usage else 0,
    )


def _started(agent: Agent, message: AIMessage, allowed: frozenset[str]) -> Generator[ToolStarted]:
    for call in message.tool_calls:
        tool = agent.tools.get(call["name"])
        if tool is None or call["id"] is None or tool.name not in allowed:
            # A name that the model made up, or of a tool that this person may not use, is not
            # shown and not saved.
            continue
        arguments = tool.checked(call["args"])
        yield ToolStarted(
            call["id"],
            tool.name,
            {}
            if arguments is None
            else arguments.model_dump(
                mode="json", exclude_none=True, exclude=set(tool.private) or None
            ),
        )


def _ended(message: ToolMessage) -> ToolEnded:
    if message.status == "success":
        return ToolEnded(message.tool_call_id)
    # Without a code it was one call too many.
    return ToolEnded(
        message.tool_call_id, ToolStatus.FAILED, message.artifact or "TOO_MANY_TOOL_CALLS"
    )
