"""Lets an agent answer a message. What it says goes out piece by piece."""

import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import closing
from typing import Any, cast

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from app.ai.agents.factory import Agent, AgentProfile, build_agent
from app.ai.context import AnswerContext, Watch, WatchModel
from app.ai.ports import ChatModels, TokenLimits
from app.ai.services.messages import build_messages
from app.application.conversations.run_ports import (
    AnswerError,
    ModelCalled,
    Output,
    Question,
    RunDirectory,
    TextPiece,
    ToolEnded,
    ToolStarted,
)
from app.application.ports import UnitOfWorkFactory
from app.domain.conversations.enums import RunError, ToolStatus
from app.domain.conversations.runs import TIME_LIMIT
from app.domain.organizations.enums import Role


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
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._directory = directory
        self._agents = {profile.role: build_agent(profile, models) for profile in profiles}
        self._limits = limits
        self._clock = clock

    @property
    def roles(self) -> frozenset[Role]:
        return frozenset(self._agents)

    def answer(self, question: Question) -> Generator[Output]:
        agent = self._agents[question.conversation.role]
        self._check_limits(question)
        watch = Watch(deadline=self._clock() + TIME_LIMIT.total_seconds(), clock=self._clock)
        context = AnswerContext(
            question=question, open_unit_of_work=self._open_unit_of_work, watch=watch
        )
        steps = agent.graph.stream(
            {"messages": build_messages(agent, context)},
            context=context,
            config={"callbacks": [WatchModel(watch)]},
            stream_mode=["messages", "updates"],
        )
        with closing(cast("Generator[tuple[str, Any]]", steps)):
            try:
                yield from _outputs(agent, steps)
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


def _outputs(agent: Agent, steps: Any) -> Generator[Output]:
    speaking: str | None = None
    ends_line = False
    open_calls: set[str] = set()
    for kind, data in steps:
        if kind == "messages":
            piece = data[0]
            if isinstance(piece, AIMessageChunk) and piece.text:
                if speaking not in (None, piece.id) and not ends_line:
                    # It said something before it looked something up.
                    yield TextPiece("\n\n")
                speaking = piece.id
                ends_line = piece.text.endswith("\n")
                yield TextPiece(piece.text)
            continue
        for message in _messages(data):
            if isinstance(message, AIMessage):
                yield _called(agent, message)
                if message.response_metadata.get("finish_reason") == "length":
                    # It ends in the middle of a sentence, so it is no whole answer.
                    raise AnswerError(RunError.ANSWER_FAILED)
                for output in _started(agent, message):
                    open_calls.add(output.call_id)
                    yield output
            elif isinstance(message, ToolMessage) and message.tool_call_id in open_calls:
                open_calls.remove(message.tool_call_id)
                yield _ended(message)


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


def _started(agent: Agent, message: AIMessage) -> Generator[ToolStarted]:
    for call in message.tool_calls:
        tool = agent.tools.get(call["name"])
        if tool is None or call["id"] is None:
            continue  # A name that the model made up is not shown and not saved.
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
