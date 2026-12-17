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


def _first_look(conversation: ConversationRecord) -> tuple[AgentTool[Any], ...]:
    if conversation.complaint_id is not None:
        return (GET_COMPLAINT_DETAILS,)
    # Somebody who reports a problem should not wait until the model has looked for these.
    return (GET_MY_COMPLAINTS, GET_CUSTOMER_ASSETS)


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
        CREATE_COMPLAINT,
        CANCEL_COMPLAINT,
        REOPEN_COMPLAINT,
        SUBMIT_REQUESTED_INFORMATION,
        ADD_COMPLAINT_NOTE,
    ),
    first_look=_first_look,
)
