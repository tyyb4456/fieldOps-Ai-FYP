"""Persistence that the organization and invitation use cases need."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.organizations.enums import (
    InvitationStatus,
    MembershipStatus,
    StaffRole,
    UserStatus,
)
from app.domain.organizations.rules import ClaimState


@dataclass(frozen=True, slots=True, kw_only=True)
class Member:
    """A staff membership with the person's details."""

    id: UUID
    user_id: UUID
    display_name: str
    email: str
    role: StaffRole
    status: MembershipStatus
    user_status: UserStatus
    version: int


class MemberRepository(Protocol):
    def list(self, *, after_id: UUID | None, limit: int) -> Sequence[Member]: ...

    def lock(self, member_id: UUID) -> Member:
        """Read a member. Until the transaction ends, no other membership change can run
        in this organization, so counting admins is safe."""
        ...

    def has_other_active_admin(self, member_id: UUID) -> bool: ...

    def open_work_orders(self, member_id: UUID) -> Sequence[str]:
        """References of work orders this person is assigned to and has not finished."""
        ...

    def update(self, member_id: UUID, *, role: StaffRole, status: MembershipStatus) -> Member: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class InvitationDelivery:
    id: UUID
    email: str
    status: InvitationStatus
    expires_at: datetime | None
    # The person already signs in, so they need no email from Clerk.
    user_is_linked: bool


class InvitationRepository(Protocol):
    def lock_for_claim(self, invitation_id: UUID) -> ClaimState: ...

    def accept(self, invitation_id: UUID, *, clerk_user_id: str, now: datetime) -> None:
        """Link and activate the person, activate the membership, and close the invitation."""
        ...

    def delivery(self, invitation_id: UUID) -> InvitationDelivery: ...

    def mark_pending(self, invitation_id: UUID) -> None:
        """Open it for sending. Counts as a resend if it was sent before."""
        ...

    def mark_sent(
        self,
        invitation_id: UUID,
        *,
        clerk_invitation_id: str | None,
        sent_at: datetime,
        expires_at: datetime,
    ) -> None: ...

    def mark_failed(self, invitation_id: UUID, *, error_class: str) -> None: ...


class OrganizationSetup(Protocol):
    """Writes used only by the bootstrap command."""

    def name_is_taken(self, name: str) -> bool: ...

    def create_organization(self, *, name: str, time_zone: str) -> None: ...

    def add_first_admin(self, *, email: str, display_name: str) -> UUID:
        """Create the person if needed, their membership, and the invitation. Returns its ID."""
        ...
