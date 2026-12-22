"""What a model gets to read for one answer, besides its rules (Doc 05 §8).

The app makes the first look-ups itself, with the tools of the agent. So the facts about this chat
are fresh in every answer, a model that forgets to look something up has them too, and one call
of the model can be enough. They come as the result of a tool and never as a part of the rules,
because texts of people are in them. A person cannot write such a result.
"""

from collections.abc import Mapping, Sequence

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall, ToolMessage

from app.ai.agents.factory import Agent
from app.ai.context import AnswerContext
from app.ai.text import shorten
from app.ai.tools.base import run_tool
from app.application.conversations.ports import MessageRecord
from app.domain.conversations.enums import MessageType, RunOutcome

# In characters: for one earlier message, and for all of them.
EARLIER_MESSAGE = 2000
EARLIER_TOGETHER = 8000
_NOT_FINISHED = " […]"


def build_messages(agent: Agent, context: AnswerContext) -> list[AnyMessage]:
    question = context.question
    return [
        *_remembered(question.earlier),
        HumanMessage(question.text),
        *_first_look(agent, context),
    ]


def _remembered(earlier: Sequence[MessageRecord]) -> list[AnyMessage]:
    """The newest that fit. Cards are left out: what they show is in the facts, as it is now."""
    kept: list[AnyMessage] = []
    space = EARLIER_TOGETHER
    for message in reversed(earlier):
        if message.type is MessageType.CARD or not message.content.strip():
            continue
        text = shorten(message.content, EARLIER_MESSAGE)
        if message.type is MessageType.ASSISTANT and message.outcome not in (
            None,
            RunOutcome.COMPLETED,
        ):
            text += _NOT_FINISHED
        space -= len(text)
        if space < 0:
            break
        kept.append(
            HumanMessage(text) if message.type is MessageType.USER else AIMessage(content=text)
        )
    # Some providers want that a person speaks first.
    while kept and isinstance(kept[-1], AIMessage):
        kept.pop()
    return kept[::-1]


def _first_look(agent: Agent, context: AnswerContext) -> list[AnyMessage]:
    question = context.question
    found: list[tuple[str, Mapping[str, object], str]] = []
    for tool in agent.profile.first_look(question.conversation):
        if not tool.allowed_for(question.actor):
            continue
        found.append((tool.name, {}, run_tool(agent.tools, tool.name, {}, context).content))
    for tool, values in agent.profile.named_in(question.text):
        answer = run_tool(agent.tools, tool.name, values, context)
        # The complaint of this chat is there already.
        if answer.error_code is None and answer.content not in [content for *_, content in found]:
            found.append((tool.name, values, answer.content))
    if not found:
        return []
    calls = [
        ToolCall(name=name, args=dict(values), id=f"app_{place}", type="tool_call")
        for place, (name, values, _) in enumerate(found, start=1)
    ]
    return [
        AIMessage(content="", tool_calls=calls),
        *(
            ToolMessage(content, name=call["name"], tool_call_id=call["id"])
            for call, (*_, content) in zip(calls, found, strict=True)
        ),
    ]
