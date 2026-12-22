"""The Admin Agent (Doc 05 §5.5, §5.6, ADR 0012)."""

from collections.abc import Mapping
from typing import Any

from app.ai.agents.factory import AgentProfile
from app.ai.prompts import admin as prompt
from app.ai.tools.admin import (
    GET_COMPLAINT_DETAILS,
    GET_OPERATIONAL_SUMMARY,
    READ_TOOLS,
    RECORD_REVIEW_DECISION,
)
from app.ai.tools.base import AgentTool
from app.ai.tools.customer import written_references
from app.application.conversations.ports import ConversationRecord
from app.domain.organizations.enums import Role

# Complaints in one message. The model can look up more.
_NAMED_AT_MOST = 3


def _first_look(conversation: ConversationRecord) -> tuple[AgentTool[Any], ...]:
    """A chat about one complaint starts with it; a general chat with the numbers of now."""
    if conversation.complaint_id is not None:
        return (GET_COMPLAINT_DETAILS,)
    return (GET_OPERATIONAL_SUMMARY,)


def _named_in(text: str) -> list[tuple[AgentTool[Any], Mapping[str, object]]]:
    references = sorted(written_references(text))[:_NAMED_AT_MOST]
    return [(GET_COMPLAINT_DETAILS, {"reference": reference}) for reference in references]


ADMIN = AgentProfile(
    role=Role.ADMIN,
    prompt=prompt.TEXT,
    prompt_version=prompt.VERSION,
    tools=(*READ_TOOLS, RECORD_REVIEW_DECISION),
    first_look=_first_look,
    named_in=_named_in,
)
