"""Persistence that the organization and invitation use cases need."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.organizations.enums import (
    InvitationStatus,
    MembershipStatus,
    Role,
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
class InvitationTarget:
    """Who is invited, and to what."""

    user_id: UUID
    email: str
    role: Role
    technician_id: UUID | None
    customer_account_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class InvitationRecord:
    """An invitation, read under a lock."""

    id: UUID
    email: str
    status: InvitationStatus
    expires_at: datetime | None
    # How often it was asked for again.
    resend_count: int
    # The worker that is sending it, and how long nobody else may.
    claimed_by: str | None
    claimed_until: datetime | None
    # The person already signs in, so they need no email from Clerk.
    user_is_linked: bool
    # False when the person was switched off after they were invited.
    is_wanted: bool


class InvitationRepository(Protocol):
    def lock_for_claim(self, invitation_id: UUID) -> ClaimState: ...

    def accept(self, invitation_id: UUID, *, clerk_user_id: str, now: datetime) -> None:
        """Link and activate the person, activate the membership, and close the invitation."""
        ...

    def lock(self, invitation_id: UUID) -> InvitationRecord: ...

    def requested_since(self, since: datetime) -> Sequence[datetime]:
        """New and resent ones. Until the transaction ends, nobody else in this organization can
        ask for more, so the number stays true."""
        ...

    def add(self, target: InvitationTarget, *, invited_by: UUID | None) -> UUID: ...

    def mark_pending(self, invitation_id: UUID) -> None:
        """Open it for sending once more."""
        ...

    def start_sending(self, invitation_id: UUID, *, claim: str, until: datetime) -> None: ...

    def stop_sending(self, invitation_id: UUID) -> None: ...

    def mark_revoked(self, invitation_id: UUID) -> None: ...

    def mark_expired(self, invitation_id: UUID) -> None: ...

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
