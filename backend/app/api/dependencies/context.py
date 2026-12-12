"""Request dependencies: who is calling, and how to open a transaction for them."""

from typing import Annotated

from fastapi import Depends, Request

from app.application.context import ActorContext
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import AuthenticationRequiredError
from app.infrastructure.database.unit_of_work import SqlUnitOfWork


def get_actor_context() -> ActorContext:
    """Refuses everyone until Phase 2 builds the context from a verified Clerk session."""
    raise AuthenticationRequiredError()


def get_unit_of_work_factory(request: Request) -> UnitOfWorkFactory:
    session_factory = request.app.state.session_factory

    def open_unit_of_work(actor: ActorContext) -> UnitOfWork:
        return SqlUnitOfWork(session_factory, actor)

    return open_unit_of_work


CurrentActor = Annotated[ActorContext, Depends(get_actor_context)]
UnitOfWorkFactoryDep = Annotated[UnitOfWorkFactory, Depends(get_unit_of_work_factory)]
