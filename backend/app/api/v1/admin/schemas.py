from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domain.organizations.enums import MembershipStatus, StaffRole


class MemberDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    display_name: str
    email: str
    role: StaffRole
    status: MembershipStatus
    version: int


class MemberPage(BaseModel):
    items: list[MemberDetails]
    next_cursor: str | None


class MemberUpdate(BaseModel):
    """Unknown fields are refused, so nobody can believe that a sent organization or actor
    had an effect."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ] = Field(description="Saved in the audit log.")
    role: StaffRole | None = None
    status: Literal[MembershipStatus.ACTIVE, MembershipStatus.INACTIVE] | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if self.role is None and self.status is None:
            raise ValueError("send a role, a status, or both")
        return self
