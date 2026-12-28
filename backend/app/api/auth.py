"""Puts the sign-in parts together for one application instance."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.application.identity.ports import IdentityProvider, OpenInvitation, SessionVerifier
from app.application.identity.sign_in import IdentifyPerson
from app.application.invitations.claim import ClaimInvitations
from app.common.exceptions import ServiceUnavailableError
from app.config import Settings
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.external_services.clerk_client import ClerkClient
from app.infrastructure.external_services.clerk_tokens import ClerkSessionVerifier
from app.infrastructure.repositories.identity import SqlIdentityDirectory


class MissingIdentityProvider:
    """Used without ``CLERK_SECRET_KEY``: people who are already linked can still sign in."""

    def verified_primary_email(self, clerk_user_id: str) -> str | None:
        raise ServiceUnavailableError()

    def open_invitations(self, *, email: str, reference: UUID) -> Sequence[OpenInvitation]:
        raise ServiceUnavailableError()

    def create_invitation(
        self,
        *,
        email: str,
        reference: UUID,
        send_number: int,
        redirect_url: str,
        expires_in_days: int,
    ) -> str:
        raise ServiceUnavailableError()

    def revoke_invitation(self, provider_id: str) -> None:
        raise ServiceUnavailableError()

    def delete_invitation(self, provider_id: str) -> None:
        raise ServiceUnavailableError()

    def delete_person(self, clerk_user_id: str) -> None:
        raise ServiceUnavailableError()


@dataclass(frozen=True, slots=True)
class AuthServices:
    # None when Clerk is not configured. Every sign-in is then refused.
    session_verifier: SessionVerifier | None
    identify_person: IdentifyPerson


def build_auth(
    session_verifier: SessionVerifier | None,
    provider: IdentityProvider,
    session_factory: sessionmaker[Session],
) -> AuthServices:
    directory = SqlIdentityDirectory(session_factory)
    claim = ClaimInvitations(directory, provider, unit_of_work_factory(session_factory))
    return AuthServices(session_verifier, IdentifyPerson(directory, claim))


def build_session_verifier(settings: Settings) -> SessionVerifier | None:
    """Fetches nothing: the signing keys are loaded with the first token."""
    if settings.clerk_issuer is None or settings.clerk_jwks_url is None:
        return None
    return ClerkSessionVerifier(
        issuer=settings.clerk_issuer,
        jwks_url=settings.clerk_jwks_url,
        authorized_parties=settings.clerk_authorized_parties,
    )


def build_identity_provider(settings: Settings) -> IdentityProvider:
    if settings.clerk_secret_key is None:
        return MissingIdentityProvider()
    return ClerkClient(settings.clerk_secret_key.get_secret_value())
