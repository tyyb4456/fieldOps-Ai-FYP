"""Turns off single agents and tools, without a release (ADR 0016).

``AGENTS_OFF`` and ``TOOLS_OFF`` are read at the start of the API and of a worker. What is off is
taken out of the profile of its agent. So it does not exist: the model is not offered it, the app
does not run it before an answer, and a model that asks for it anyway gets ``UNKNOWN_TOOL``.

A name that nobody knows stops the start. Otherwise a typing mistake would leave a tool on while
everybody believes that it is off.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from app.ai.agents.admin import ADMIN
from app.ai.agents.customer import CUSTOMER
from app.ai.agents.factory import AgentProfile
from app.ai.agents.technician import TECHNICIAN
from app.ai.investigation.search import TOOL_NAME
from app.ai.tools.base import AgentTool
from app.application.conversations.ports import ConversationRecord

INVESTIGATION = "investigation"
CHAT_AGENTS = (CUSTOMER, ADMIN, TECHNICIAN)

_TOOLS: Mapping[str, frozenset[str]] = {
    **{agent.role.value: frozenset(tool.name for tool in agent.tools) for agent in CHAT_AGENTS},
    INVESTIGATION: frozenset({TOOL_NAME}),
}


def _refuse_unknown(setting: str, given: Collection[str], known: Collection[str]) -> None:
    if unknown := sorted(set(given) - set(known)):
        raise ValueError(f"{setting} has names that do not exist: {', '.join(unknown)}")


@dataclass(frozen=True, slots=True)
class Switches:
    # "customer", "admin", "technician", "investigation".
    agents_off: frozenset[str] = frozenset()
    # "create_complaint" for every agent that has it, or "admin.get_complaint_details" for one.
    tools_off: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _refuse_unknown("AGENTS_OFF", self.agents_off, _TOOLS)
        names = {name for tools in _TOOLS.values() for name in tools}
        for_one = {f"{agent}.{name}" for agent, tools in _TOOLS.items() for name in tools}
        _refuse_unknown("TOOLS_OFF", self.tools_off, names | for_one)

    def has_tool(self, agent: str, name: str) -> bool:
        return self.tools_off.isdisjoint({name, f"{agent}.{name}"})

    @property
    def investigates(self) -> bool:
        """Without its only tool, the model could only guess."""
        return INVESTIGATION not in self.agents_off and self.has_tool(INVESTIGATION, TOOL_NAME)

    def profiles(self, all_of_them: Sequence[AgentProfile] = CHAT_AGENTS) -> list[AgentProfile]:
        """The agents of the chat that are on, each only with its tools that are on."""
        return [
            self._without(profile)
            for profile in all_of_them
            if profile.role.value not in self.agents_off
        ]

    def _without(self, profile: AgentProfile) -> AgentProfile:
        def is_on(tool: AgentTool[Any]) -> bool:
            return self.has_tool(profile.role.value, tool.name)

        def first_look(conversation: ConversationRecord) -> list[AgentTool[Any]]:
            return [tool for tool in profile.first_look(conversation) if is_on(tool)]

        def named_in(text: str) -> list[tuple[AgentTool[Any], Mapping[str, object]]]:
            return [(tool, values) for tool, values in profile.named_in(text) if is_on(tool)]

        return replace(
            profile,
            tools=tuple(tool for tool in profile.tools if is_on(tool)),
            first_look=first_look,
            named_in=named_in,
        )
