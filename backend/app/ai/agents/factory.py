"""The one factory for agents (Doc 05 §4.4). A profile says what is different between them."""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast, override

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRequest,
    ModelResponse,
    ToolCallLimitMiddleware,
    ToolCallRequest,
)
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from app.ai.context import AnswerContext
from app.ai.ports import ChatModels
from app.ai.tools.base import AgentTool, run_tool
from app.application.conversations.ports import ConversationRecord
from app.application.conversations.run_ports import AnswerError
from app.domain.conversations.enums import RunError
from app.domain.organizations.enums import Role

logger = logging.getLogger(__name__)

# For one answer.
MODEL_CALLS = 6
TOOL_CALLS = 8


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentProfile:
    role: Role
    prompt: str
    prompt_version: str
    # Only these. What is not here does not exist for the agent.
    tools: tuple[AgentTool[Any], ...]
    # Those of them that the app runs itself before every answer, without arguments.
    first_look: Callable[[ConversationRecord], Sequence[AgentTool[Any]]] = lambda _: ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Agent:
    profile: AgentProfile
    tools: Mapping[str, AgentTool[Any]]
    graph: CompiledStateGraph[Any, AnswerContext, Any, Any]


class _CallModel(AgentMiddleware[Any, AnswerContext, Any]):
    """Asks the main model, and the reserve when the provider does not work."""

    def __init__(self, models: ChatModels) -> None:
        super().__init__()
        self._models = models

    @override
    def wrap_model_call(
        self,
        request: ModelRequest[AnswerContext],
        handler: Callable[[ModelRequest[AnswerContext]], ModelResponse[Any]],
    ) -> ModelResponse[Any] | AIMessage:
        watch = request.runtime.context.watch
        options = [request]
        if self._models.reserve is not None:
            options.append(request.override(model=self._models.reserve))
        for option in options:
            watch.check()
            watch.has_spoken = False
            try:
                response = handler(option)
            except Exception as error:
                if not self._models.is_unavailable(error):
                    raise
                # Only what kind of error it is. Its text can contain parts of the request.
                logger.warning(
                    "a model is not available",
                    extra={
                        "model": getattr(option.model, "model_name", None),
                        "error_type": type(error).__name__,
                        "status": getattr(error, "status_code", None),
                        "provider_code": getattr(error, "code", None),
                    },
                )
                if watch.has_spoken:
                    break  # The person has read the beginning. Another one would start again.
            else:
                for message in response.result:
                    if isinstance(message, AIMessage):
                        for call in message.tool_calls:
                            call["args"] = self._models.repair(call["args"])
                return response
        raise AnswerError(RunError.ASSISTANT_UNAVAILABLE)


class _CallTools(AgentMiddleware[Any, AnswerContext, Any]):
    """Every tool call goes through ``run_tool``, also one that does not exist."""

    def __init__(self, tools: Mapping[str, AgentTool[Any]]) -> None:
        super().__init__()
        self._tools = tools

    @override
    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        call = request.tool_call
        # The library does not say which type it has, but ``context_schema`` does.
        context = cast("AnswerContext", request.runtime.context)
        answer = run_tool(self._tools, call["name"], call["args"], context)
        return ToolMessage(
            answer.content,
            name=call["name"],
            tool_call_id=call["id"],
            status="success" if answer.error_code is None else "error",
            # For us. The model does not get it.
            artifact=answer.error_code,
        )


def build_agent(profile: AgentProfile, models: ChatModels) -> Agent:
    tools = {tool.name: tool for tool in profile.tools}
    middleware: list[AgentMiddleware[Any, AnswerContext, Any]] = [
        ModelCallLimitMiddleware(run_limit=MODEL_CALLS, exit_behavior="error"),
        ToolCallLimitMiddleware(run_limit=TOOL_CALLS, exit_behavior="continue"),
        _CallModel(models),
        _CallTools(tools),
    ]
    graph = create_agent(
        models.main,
        [tool.for_model() for tool in profile.tools],
        system_prompt=profile.prompt,
        middleware=middleware,
        context_schema=AnswerContext,
        name=f"{profile.role.value}_agent",
    )
    return Agent(profile=profile, tools=tools, graph=graph)
