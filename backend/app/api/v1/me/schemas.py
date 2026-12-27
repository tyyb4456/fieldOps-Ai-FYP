from uuid import UUID

from pydantic import BaseModel, Field

from app.api.v1.complaints.schemas import AssetDetails
from app.application.permissions import Permission
from app.domain.organizations.enums import Role


class UserProfile(BaseModel):
    id: UUID
    display_name: str
    email: str
    emails_enabled: bool = Field(
        description="Whether emails about notifications are wanted. The list in the app always"
        " has everything."
    )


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
    chat_areas: list[Role] = Field(
        description="In which of the person's roles somebody answers. In the others the app hides"
        " the chat."
    )


class OwnAssetOut(AssetDetails):
    customer_account_id: UUID
    account_name: str


class OwnAssetPage(BaseModel):
    items: list[OwnAssetOut]
    next_cursor: str | None


class EmailSwitch(BaseModel):
    model_config = {"extra": "forbid"}

    enabled: bool
