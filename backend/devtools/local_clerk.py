"""A stand-in for Clerk on this computer: it knows everybody in the local database.

It sends no email. Whoever was invited appears in the list of the local sign-in instead.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.identity.ports import OpenInvitation
from app.common.exceptions import IdentityProviderRejectedError
from app.domain.organizations.enums import InvitationStatus
from app.infrastructure.database.models import User, UserInvitation

# Invitations to these addresses fail, to see how that looks.
REFUSED_DOMAIN = "@refused.example.com"


def local_id(email: str) -> str:
    """What the stand-in calls a person."""
    return f"local_{email}"


@dataclass
class LocalClerk:
    """Implements ``IdentityProvider``."""

    session_factory: sessionmaker[Session]
    _open: dict[UUID, list[OpenInvitation]] = field(default_factory=dict)

    def verified_primary_email(self, clerk_user_id: str) -> str | None:
        return clerk_user_id.removeprefix("local_")

    def open_invitations(self, *, email: str, reference: UUID) -> Sequence[OpenInvitation]:
        return list(self._open.get(reference, ()))

    def create_invitation(
        self,
        *,
        email: str,
        reference: UUID,
        send_number: int,
        redirect_url: str,
        expires_in_days: int,
    ) -> str:
        if email.endswith(REFUSED_DOMAIN):
            raise IdentityProviderRejectedError(details={"error_class": "invalid_email_address"})
        created = OpenInvitation(id=f"inv_{uuid4().hex}", send_number=send_number)
        self._open.setdefault(reference, []).append(created)
        return created.id

    def revoke_invitation(self, provider_id: str) -> None:
        for reference, found in self._open.items():
            self._open[reference] = [one for one in found if one.id != provider_id]

    def delete_invitation(self, provider_id: str) -> None:
        self.revoke_invitation(provider_id)

    def delete_person(self, clerk_user_id: str) -> None:
        """It has no accounts of its own: ``people`` reads the database."""

    def people(self) -> list[User]:
        """Who could sign in with the real Clerk: those who have done it, and those who have an
        invitation."""
        invited = select(UserInvitation.user_id).where(
            UserInvitation.status == InvitationStatus.SENT,
            UserInvitation.expires_at > datetime.now(UTC),
        )
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(User).where(User.clerk_user_id.is_not(None) | User.id.in_(invited))
                )
            )
