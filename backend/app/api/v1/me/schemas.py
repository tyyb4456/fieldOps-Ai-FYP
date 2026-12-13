from uuid import UUID

from pydantic import BaseModel

from app.application.permissions import Permission
from app.domain.organizations.enums import Role


class UserProfile(BaseModel):
    id: UUID
    display_name: str
    email: str


class OrganizationSummary(BaseModel):
    id: UUID
    name: str
    roles: list[Role]


class CustomerAccountSummary(BaseModel):
    id: UUID
    name: str


class Me(BaseModel):
    """``permissions`` are hints for the UI. The backend checks every request again."""

    user: UserProfile
    organizations: list[OrganizationSummary]
    # Null when the person belongs to several organizations and has not chosen one. The
    # fields below are then empty.
    active_organization_id: UUID | None
    roles: list[Role]
    permissions: list[Permission]
    customer_accounts: list[CustomerAccountSummary]
    technician_profile_id: UUID | None
