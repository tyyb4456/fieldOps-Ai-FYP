"""A tool, and the one way to run it (Doc 05 §6.1).

The model only chooses a name and arguments. Whose data it is comes from the ``AnswerContext``,
and every tool calls the same use case as the screens, which checks the rights.
"""

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, ConfigDict, ValidationError

from app.ai.context import AnswerContext
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.common.exceptions import AppError
from app.domain.organizations.enums import Role

logger = logging.getLogger(__name__)

UNKNOWN_TOOL = "UNKNOWN_TOOL"
INVALID_ARGUMENTS = "INVALID_ARGUMENTS"
INTERNAL_ERROR = "INTERNAL_ERROR"


class Arguments(BaseModel):
    """What the model may choose. Anything else is refused."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentTool[ArgumentsT: Arguments]:
    # One of the names in Doc 09 §15.
    name: str
    # For the model: what it does, and when to use it.
    description: str
    arguments: type[ArgumentsT]
    # Returns only what the person may see, and what can be written as JSON.
    run: Callable[[AnswerContext, ArgumentsT], Mapping[str, object]]
    # Arguments with text of a person. The record of the answer is kept without them.
    private: frozenset[str] = frozenset()
    # The person needs all of these, or the tool does not exist for them (Doc 04 §9). The use
    # case checks its own permission again.
    permissions: frozenset[Permission] = frozenset()
    # How often in one answer. None: only the limit for all tools together.
    at_most: int | None = None

    def allowed_for(self, actor: ActorContext) -> bool:
        return self.permissions <= actor.permissions

    def checked(self, values: Mapping[str, object]) -> ArgumentsT | None:
        try:
            return self.arguments.model_validate(values)
        except ValidationError:
            return None

    def what_is_wrong(self, values: Mapping[str, object]) -> str:
        """So that the model can correct itself. Only names and rules, never what it has sent."""
        try:
            self.arguments.model_validate(values)
        except ValidationError as error:
            found = error.errors(include_input=False, include_context=False, include_url=False)
            return "; ".join(
                f"{'.'.join(map(str, one['loc'])) or 'arguments'}: {one['msg']}" for one in found
            )
        return ""

    def for_model(self) -> BaseTool:
        """Only what it is called and what it needs. ``run_tool`` does the work."""
        return StructuredTool(
            name=self.name,
            description=self.description,
            args_schema=self.arguments,
            func=_never_called,
        )


def _never_called(**_: object) -> None:
    raise RuntimeError("tools run only through run_tool")


@dataclass(frozen=True, slots=True)
class ToolAnswer:
    content: str
    error_code: str | None = None


# Where each of them can do the same without the assistant.
_INSTEAD = {
    Role.CUSTOMER: "the page of the complaint or the form",
    Role.ADMIN: "the pages of the app",
    Role.TECHNICIAN: "the page of the job",
}


def _refused(code: str, message: str, *, role: Role, is_last_try: bool) -> ToolAnswer:
    told = {"error": code, "message": message}
    if is_last_try:
        told["what_to_do_now"] = (
            f"Use no other tool in this answer. Tell the {role.value} in their language what did"
            f" not work, and that they can use {_INSTEAD[role]} instead."
        )
    return ToolAnswer(json.dumps(told), code)


def run_tool(
    tools: Mapping[str, AgentTool[Any]],
    name: str,
    values: Mapping[str, object],
    context: AnswerContext,
    *,
    is_last_try: bool = False,
) -> ToolAnswer:
    """Never raises for a tool that fails: the model must be able to say so. ``is_last_try``: it
    gets no other one when this fails."""
    context.watch.check()
    role = context.question.conversation.role
    refused = partial(_refused, role=role, is_last_try=is_last_try)
    tool = tools.get(name)
    if tool is None or not tool.allowed_for(context.question.actor):
        return refused(UNKNOWN_TOOL, "There is no such tool.")
    arguments = tool.checked(values)
    if arguments is None:
        return refused(
            INVALID_ARGUMENTS,
            f"The arguments do not fit this tool. {tool.what_is_wrong(values)}. This is a mistake"
            f" of yours and not of the {role.value}"
            + ("." if is_last_try else ": correct it and use the tool again."),
        )
    try:
        found = tool.run(context, arguments)
    except AppError as error:
        return refused(error.code, error.message)
    except Exception:
        logger.exception("a tool failed", extra={"tool": name})
        return refused(INTERNAL_ERROR, "This did not work. Nothing is known about the result.")
    return ToolAnswer(json.dumps(found, ensure_ascii=False))
