from collections.abc import Mapping
from typing import Any

from app.ai.agents.factory import AgentProfile
from app.ai.prompts import customer as prompt
from app.ai.tools.base import AgentTool
from app.ai.tools.customer import (
    CHECK_SIMILAR_COMPLAINTS,
    GET_COMPLAINT_DETAILS,
    GET_COMPLAINT_STATUS,
    GET_CUSTOMER_ASSETS,
    GET_MY_COMPLAINTS,
    GET_OPEN_INFORMATION_REQUESTS,
    SEARCH_CUSTOMER_KNOWLEDGE,
    written_references,
)
from app.ai.tools.customer_actions import (
    ADD_COMPLAINT_NOTE,
    CANCEL_COMPLAINT,
    CREATE_COMPLAINT,
    REOPEN_COMPLAINT,
    SUBMIT_REQUESTED_INFORMATION,
)
from app.application.conversations.ports import ConversationRecord
from app.domain.organizations.enums import Role

# Complaints in one message. The model can look up more.
_NAMED_AT_MOST = 3


def _first_look(conversation: ConversationRecord) -> tuple[AgentTool[Any], ...]:
    if conversation.complaint_id is not None:
        return (GET_COMPLAINT_DETAILS,)
    # Somebody who reports a problem should not wait until the model has looked for these.
    return (GET_MY_COMPLAINTS, GET_CUSTOMER_ASSETS)


def _named_in(text: str) -> list[tuple[AgentTool[Any], Mapping[str, object]]]:
    """Models have said that a complaint does not exist, without looking it up. "PM-50" looks like a
    reference too, but nothing is found for it."""
    references = sorted(written_references(text))[:_NAMED_AT_MOST]
    return [(GET_COMPLAINT_DETAILS, {"reference": reference}) for reference in references]


CUSTOMER = AgentProfile(
    role=Role.CUSTOMER,
    prompt=prompt.TEXT,
    prompt_version=prompt.VERSION,
    tools=(
        GET_MY_COMPLAINTS,
        GET_COMPLAINT_STATUS,
        GET_COMPLAINT_DETAILS,
        GET_OPEN_INFORMATION_REQUESTS,
        GET_CUSTOMER_ASSETS,
        CHECK_SIMILAR_COMPLAINTS,
        SEARCH_CUSTOMER_KNOWLEDGE,
        CREATE_COMPLAINT,
        CANCEL_COMPLAINT,
        REOPEN_COMPLAINT,
        SUBMIT_REQUESTED_INFORMATION,
        ADD_COMPLAINT_NOTE,
    ),
    first_look=_first_look,
    named_in=_named_in,
)
