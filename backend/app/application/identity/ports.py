"""What sign-in needs from the infrastructure.

``SessionVerifier`` and ``IdentityProvider`` talk to Clerk, so they are never used
inside a transaction (Doc 02 §2.17).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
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


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenInvitation:
    """An invitation that the provider has sent and that can still be used."""

    id: str
    # The same number that ``create_invitation`` was given.
    send_number: int


class IdentityProvider(Protocol):
    """Every method raises ``ServiceUnavailableError`` when the outcome is unknown or temporary.

    If the provider says when to come back, it is a ``PostponedError``.
    """

    def verified_primary_email(self, clerk_user_id: str) -> str | None:
        """The person's primary email in normalized form, only if it is verified."""
        ...

    def open_invitations(self, *, email: str, reference: UUID) -> Sequence[OpenInvitation]:
        """Those created for ``reference`` that are still open."""
        ...

    def create_invitation(
        self,
        *,
        email: str,
        reference: UUID,
        send_number: int,
        redirect_url: str,
        expires_in_days: int,
    ) -> str:
        """Email an invitation. Raises ``IdentityProviderRejectedError`` if it can never work."""
        ...

    def revoke_invitation(self, provider_id: str) -> None:
        """Its link stops working. Does nothing if it was used or revoked already."""
        ...

    def delete_invitation(self, provider_id: str) -> None:
        """With the address and the copies of the email. Does nothing if it is not there."""
        ...

    def delete_person(self, clerk_user_id: str) -> None:
        """The whole account, for every organization. Does nothing if it is not there."""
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
    # Emails about notifications.
    emails_enabled: bool
    status: UserStatus
    memberships: tuple[Membership, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class InvitationRef:
    id: UUID
    organization_id: UUID
    user_id: UUID


class IdentityDirectory(Protocol):
    """Reads across organizations, because the organization is not known yet.

    Only sign-in, operator commands, and workers use it. Everything else goes through a unit
    of work, which is bound to one organization.
    """

    def find_person(self, clerk_user_id: str) -> Person | None: ...

    def find_person_by_id(self, user_id: UUID) -> Person | None:
        """For a worker that acts for somebody. None: they have never signed in."""
        ...

    def claimable_invitations(self, email: str) -> Sequence[InvitationRef]:
        """Sent and unexpired invitations for this normalized email."""
        ...

    def has_claimable_invitation(self, user_id: UUID) -> bool: ...

    def find_invitation(self, invitation_id: UUID) -> InvitationRef | None: ...

    def overdue_invitations(self, *, now: datetime, limit: int) -> Sequence[InvitationRef]:
        """Sent, but not used in time, and not marked as expired yet."""
        ...

    def forgotten_invitations(self, *, before: datetime, limit: int) -> Sequence[InvitationRef]:
        """Waiting to be sent since ``before``, and no event will send them."""
        ...
