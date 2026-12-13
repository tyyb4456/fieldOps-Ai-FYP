"""What sign-in needs from the infrastructure.

``SessionVerifier`` and ``IdentityProvider`` talk to Clerk, so they are never used
inside a transaction (Doc 02 §2.17).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.domain.organizations.enums import StaffRole, UserStatus


@dataclass(frozen=True, slots=True)
class VerifiedSession:
    """Proof of who is calling. It says nothing about what they may do."""

    clerk_user_id: str


class SessionVerifier(Protocol):
    def verify(self, token: str) -> VerifiedSession:
        """Raises ``AuthenticationRequiredError`` for any token that is not valid.

        Raises ``ServiceUnavailableError`` when the signing keys cannot be loaded.
        """
        ...


class IdentityProvider(Protocol):
    """Every method raises ``ServiceUnavailableError`` when the outcome is unknown or temporary."""

    def verified_primary_email(self, clerk_user_id: str) -> str | None:
        """The person's primary email in normalized form, only if it is verified."""
        ...

    def find_open_invitation(self, *, email: str, reference: UUID) -> str | None:
        """The provider's ID of the invitation created for ``reference``, if it is still open."""
        ...

    def create_invitation(
        self, *, email: str, reference: UUID, redirect_url: str, expires_in_days: int
    ) -> str:
        """Email an invitation. Raises ``IdentityProviderRejectedError`` if it can never work."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerAccountRef:
    id: UUID
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Membership:
    """What one person is in one organization. Only active memberships are ever loaded."""

    organization_id: UUID
    organization_name: str
    staff_role: StaffRole | None
    technician_profile_id: UUID | None
    customer_accounts: tuple[CustomerAccountRef, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Person:
    user_id: UUID
    clerk_user_id: str
    display_name: str
    email: str
    status: UserStatus
    memberships: tuple[Membership, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class InvitationRef:
    id: UUID
    organization_id: UUID
    user_id: UUID


class IdentityDirectory(Protocol):
    """Reads across organizations, because the organization is not known yet.

    Only sign-in and operator commands use it. Everything else goes through a unit
    of work, which is bound to one organization.
    """

    def find_person(self, clerk_user_id: str) -> Person | None: ...

    def claimable_invitations(self, email: str) -> Sequence[InvitationRef]:
        """Sent and unexpired invitations for this normalized email."""
        ...

    def has_claimable_invitation(self, user_id: UUID) -> bool: ...

    def find_invitation(self, invitation_id: UUID) -> InvitationRef | None: ...
