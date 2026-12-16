from app.ai.agents.factory import AgentProfile
from app.ai.prompts import customer as prompt
from app.ai.tools.customer import GET_COMPLAINT_STATUS, GET_MY_COMPLAINTS
from app.domain.organizations.enums import Role

CUSTOMER = AgentProfile(
    role=Role.CUSTOMER,
    prompt=prompt.TEXT,
    prompt_version=prompt.VERSION,
    tools=(GET_MY_COMPLAINTS, GET_COMPLAINT_STATUS),
)
