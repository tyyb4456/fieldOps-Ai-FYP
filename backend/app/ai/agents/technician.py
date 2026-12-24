"""The Technician Agent (Doc 05 §5.3, §5.6, ADR 0013)."""

from collections.abc import Mapping
from typing import Any

from app.ai.agents.factory import AgentProfile
from app.ai.prompts import technician as prompt
from app.ai.tools.base import AgentTool
from app.ai.tools.customer import written_references
from app.ai.tools.technician import (
    GET_MY_WORK_ORDERS,
    GET_WORK_ORDER_DETAILS,
    JOB_PREFIX,
    READ_TOOLS,
)
from app.ai.tools.technician_actions import RECORD_PARTS_USED, RECORD_TECHNICIAN_OBSERVATION
from app.ai.tools.technician_cards import CARD_TOOLS
from app.application.conversations.ports import ConversationRecord
from app.domain.organizations.enums import Role

# Jobs in one message. The model can look up more.
_NAMED_AT_MOST = 3


def _first_look(conversation: ConversationRecord) -> tuple[AgentTool[Any], ...]:
    """A chat about one job starts with it; a general chat with the open jobs."""
    if conversation.work_order_id is not None:
        return (GET_WORK_ORDER_DETAILS,)
    return (GET_MY_WORK_ORDERS,)


def _named_in(text: str) -> list[tuple[AgentTool[Any], Mapping[str, object]]]:
    jobs = sorted(one for one in written_references(text) if one.startswith(JOB_PREFIX))
    return [(GET_WORK_ORDER_DETAILS, {"job": job}) for job in jobs[:_NAMED_AT_MOST]]


TECHNICIAN = AgentProfile(
    role=Role.TECHNICIAN,
    prompt=prompt.TEXT,
    prompt_version=prompt.VERSION,
    tools=(*READ_TOOLS, RECORD_TECHNICIAN_OBSERVATION, RECORD_PARTS_USED, *CARD_TOOLS),
    first_look=_first_look,
    named_in=_named_in,
)
