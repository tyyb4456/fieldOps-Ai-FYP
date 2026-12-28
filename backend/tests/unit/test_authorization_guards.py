"""Nobody can forget the permission check: these tests find new code by themselves."""

import importlib
import inspect
import pkgutil
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import BaseRoute

import app.application
from app.api.dependencies.context import get_verified_session
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.common.exceptions import PermissionDeniedError
from app.common.types import ActionSource, ActorType
from app.config import Settings
from app.main import create_app

# These take no actor, because nobody is signed in yet or only the operator can call them.
# Every entry needs a reason in the docstring of its class.
WITHOUT_PERMISSION = {
    "IdentifyPerson": "finds out who the caller is",
    "ClaimInvitations": "the invitation and the verified email are the proof",
    "CreateOrganization": "only the operator command calls it",
    "SendInvitation": "only the system calls it",
    "SendRequestedInvitation": "only a worker calls it",
    "RevokeAtProvider": "only a worker calls it",
    "ExpireInvitations": "only the scheduler calls it",
    "ResumeInvitations": "only the scheduler calls it",
    "ValidateImport": "only a worker calls it",
    "ApplyImport": "only a worker calls it, and it checks the admin who confirmed the import",
    "ExpireImports": "only the scheduler calls it",
    "ResumeImports": "only the scheduler calls it",
    "PurgeImports": "only the scheduler calls it",
    "DiscardUnusedFiles": "only the scheduler calls it",
    "CheckFile": "only a worker calls it",
    "ResumeFileChecks": "only the scheduler calls it",
    "CheckDocument": "only a worker calls it",
    "PrepareDocument": "only a worker calls it",
    "PrepareForNewModel": "only the operator command calls it",
    "ResumeDocumentChecks": "only the scheduler calls it",
    "DeleteRejectedDocuments": "only the scheduler calls it",
    "InterruptLostRuns": "only the running processes call it",
    "DeleteOldRunEvents": "only the scheduler calls it",
    "DeleteOldNotifications": "only the scheduler calls it",
    "SendEmail": "only a worker calls it",
    "ResumeEmails": "only the scheduler calls it",
    "SendReminders": "only the scheduler calls it",
}


def _use_cases() -> dict[str, type[Any]]:
    """Every class under ``app.application`` with an ``execute`` method."""
    found: dict[str, type[Any]] = {}
    for module_info in pkgutil.walk_packages(app.application.__path__, "app.application."):
        module = importlib.import_module(module_info.name)
        for name, value in vars(module).items():
            defined_here = inspect.isclass(value) and value.__module__ == module.__name__
            if defined_here and callable(getattr(value, "execute", None)):
                found[name] = value
    # A base without a permission of its own, such as ``OrdinaryDecision``: only its subclasses
    # are used, and each of them is checked.
    return {
        name: value
        for name, value in found.items()
        if hasattr(value, "required_permission") or not value.__subclasses__()
    }


USE_CASES = _use_cases()
PROTECTED = sorted(set(USE_CASES) - set(WITHOUT_PERMISSION))


def test_the_exceptions_are_still_needed() -> None:
    assert set(WITHOUT_PERMISSION) <= set(USE_CASES)
    for name in WITHOUT_PERMISSION:
        assert "actor" not in inspect.signature(USE_CASES[name].execute).parameters
    assert PROTECTED


@pytest.mark.parametrize("name", PROTECTED)
def test_every_use_case_checks_permission_before_it_opens_a_transaction(name: str) -> None:
    use_case = USE_CASES[name]
    # Several permissions mean that any one of them is enough.
    required = use_case.required_permission
    needed = {required} if isinstance(required, Permission) else set(required)
    assert needed
    open_unit_of_work = MagicMock()
    others = frozenset(Permission) - needed
    actor = ActorContext(
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=uuid4(),
        source=ActionSource.API,
        permissions=others,
    )
    parameters = list(inspect.signature(use_case.execute).parameters.values())[2:]
    positional = [MagicMock() for p in parameters if p.kind is not p.KEYWORD_ONLY]
    named = {p.name: MagicMock() for p in parameters if p.kind is p.KEYWORD_ONLY}

    # For example the storage of files.
    needs = list(inspect.signature(use_case).parameters.values())[1:]
    tools = [MagicMock() for p in needs if p.default is p.empty]

    with pytest.raises(PermissionDeniedError):
        use_case(open_unit_of_work, *tools).execute(actor, *positional, **named)

    for tool in (open_unit_of_work, *tools):
        assert tool.mock_calls == []


def _dependency_calls(dependant: Any) -> Iterator[object]:
    yield dependant.call
    for child in dependant.dependencies:
        yield from _dependency_calls(child)


def _routes() -> list[APIRoute]:
    routes: list[BaseRoute] = create_app(Settings(_env_file=None)).routes
    return [
        context.route
        for context in iter_route_contexts(routes)
        if isinstance(context.route, APIRoute)
    ]


def test_every_route_except_health_needs_a_session() -> None:
    open_routes = {
        route.path
        for route in _routes()
        if get_verified_session not in set(_dependency_calls(route.dependant))
    }

    assert open_routes == {"/health/live", "/health/ready", "/health/background"}


def test_routes_that_use_the_database_are_not_async() -> None:
    """An ``async def`` route would stop the whole server while it waits (ADR 0003). The health
    checks wait in threads of their own, because all others can be busy (ADR 0016)."""
    found = {route.path for route in _routes() if inspect.iscoroutinefunction(route.endpoint)}
    assert found == {"/health/live", "/health/ready", "/health/background"}
