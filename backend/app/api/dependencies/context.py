"""Request dependencies: who is calling, and how to open a transaction for them.

These are plain ``def`` functions, so FastAPI runs them in its thread pool: they use the
database and sometimes wait for Clerk (ADR 0003).
"""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any, cast, override
from uuid import UUID

from fastapi import Depends, Header, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.auth import AuthServices
from app.api.errors import DATABASE
from app.application.context import ActorContext
from app.application.conversations.run_ports import RunLauncher
from app.application.identity.ports import Person, VerifiedSession
from app.application.identity.sign_in import build_actor
from app.application.limits import Limited, Limits
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import (
    AuthenticationRequiredError,
    RateLimitedError,
    ServiceUnavailableError,
)
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.observability.context import add_log_fields, current_request_id

_MOST_KNOWN = 10_000

_bearer = HTTPBearer(
    auto_error=False, scheme_name="Clerk session", description="A Clerk session token."
)


def _auth(request: Request) -> AuthServices:
    services: AuthServices = request.app.state.auth
    return services


AuthDep = Annotated[AuthServices, Depends(_auth)]


def get_verified_session(
    request: Request,
    auth: AuthDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> VerifiedSession:
    """Also counts the request, before anything asks the database."""
    if (known := getattr(request.state, "verified_session", None)) is not None:
        return cast(VerifiedSession, known)  # ``SignedInFirst`` was here before.
    if credentials is None or not credentials.credentials:
        raise AuthenticationRequiredError()
    if auth.session_verifier is None:
        raise ServiceUnavailableError()  # Clerk is not configured on this server.
    session = auth.session_verifier.verify(credentials.credentials)
    limits: Limits = request.app.state.limits
    try:
        limits.take(Limited.REQUESTS, session.clerk_user_id)
    except RateLimitedError:
        # The database is not asked any more, but an earlier request knew who it is.
        add_log_fields(person_id=_known_people(request).get(session.clerk_user_id))
        raise
    request.state.verified_session = session
    return session


def _known_people(request: Request) -> dict[str, UUID]:
    """Our IDs of people who were here since the start of this process. Only for the log."""
    known: dict[str, UUID] = request.app.state.known_people
    return known


def _identified(request: Request, session: VerifiedSession, person: Person) -> Person:
    known = _known_people(request)
    if len(known) >= _MOST_KNOWN:
        known.clear()
    known[session.clerk_user_id] = person.user_id
    add_log_fields(person_id=person.user_id)
    DATABASE.worked()
    return person


class SignedInFirst(APIRoute):
    """For routes with a large form. The framework reads a form before it looks who is calling, so
    somebody without a sign-in could fill the disk. Here they are refused before that."""

    @override
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handle_signed_in(request: Request) -> Response:
            if request.method == "POST":
                credentials = await _bearer(request)
                # It can wait for Clerk's keys and for Redis.
                await run_in_threadpool(get_verified_session, request, _auth(request), credentials)
            return await handle(request)

        return handle_signed_in


SessionDep = Annotated[VerifiedSession, Depends(get_verified_session)]


def get_current_person(request: Request, auth: AuthDep, session: SessionDep) -> Person:
    person = auth.identify_person.execute(session, request_id=current_request_id())
    return _identified(request, session, person)


def get_person_at_sign_in(request: Request, auth: AuthDep, session: SessionDep) -> Person:
    """For ``GET /me``: a person who already has an account also joins new organizations."""
    person = auth.identify_person.execute(
        session, request_id=current_request_id(), accept_new_invitations=True
    )
    return _identified(request, session, person)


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
    actor = build_actor(person, organization_id, request_id=current_request_id())
    add_log_fields(organization_id=actor.organization_id)
    return actor


def get_unit_of_work_factory(request: Request) -> UnitOfWorkFactory:
    return unit_of_work_factory(request.app.state.session_factory, request.app.state.limits)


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
