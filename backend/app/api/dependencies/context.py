"""Request dependencies: who is calling, and how to open a transaction for them.

These are plain ``def`` functions, so FastAPI runs them in its thread pool: they use the
database and sometimes wait for Clerk (ADR 0003).
"""

from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.auth import AuthServices
from app.application.context import ActorContext
from app.application.conversations.run_ports import RunLauncher
from app.application.identity.ports import Person, VerifiedSession
from app.application.identity.sign_in import build_actor
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import AuthenticationRequiredError, ServiceUnavailableError
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.observability.context import current_request_id

_bearer = HTTPBearer(
    auto_error=False, scheme_name="Clerk session", description="A Clerk session token."
)


def _auth(request: Request) -> AuthServices:
    services: AuthServices = request.app.state.auth
    return services


AuthDep = Annotated[AuthServices, Depends(_auth)]


def get_verified_session(
    auth: AuthDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> VerifiedSession:
    if credentials is None or not credentials.credentials:
        raise AuthenticationRequiredError()
    if auth.session_verifier is None:
        raise ServiceUnavailableError()  # Clerk is not configured on this server.
    return auth.session_verifier.verify(credentials.credentials)


SessionDep = Annotated[VerifiedSession, Depends(get_verified_session)]


def get_current_person(auth: AuthDep, session: SessionDep) -> Person:
    return auth.identify_person.execute(session, request_id=current_request_id())


def get_person_at_sign_in(auth: AuthDep, session: SessionDep) -> Person:
    """For ``GET /me``: a person who already has an account also joins new organizations."""
    return auth.identify_person.execute(
        session, request_id=current_request_id(), accept_new_invitations=True
    )


# The client chooses with this header, and only among its own memberships (Doc 04 §6).
OrganizationHeader = Annotated[
    str | None,
    Header(
        alias="X-Organization-Id",
        description="Needed only by people who belong to several organizations.",
    ),
]


def get_actor_context(
    person: Annotated[Person, Depends(get_current_person)],
    organization_id: OrganizationHeader = None,
) -> ActorContext:
    return build_actor(person, organization_id, request_id=current_request_id())


def get_unit_of_work_factory(request: Request) -> UnitOfWorkFactory:
    return unit_of_work_factory(request.app.state.session_factory)


def get_run_launcher(request: Request) -> RunLauncher:
    launcher: RunLauncher = request.app.state.runs
    return launcher


CurrentActor = Annotated[ActorContext, Depends(get_actor_context)]
IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=200,
        description="Send the same key again to repeat a request safely.",
    ),
]
PersonAtSignIn = Annotated[Person, Depends(get_person_at_sign_in)]
RunLauncherDep = Annotated[RunLauncher, Depends(get_run_launcher)]
UnitOfWorkFactoryDep = Annotated[UnitOfWorkFactory, Depends(get_unit_of_work_factory)]
