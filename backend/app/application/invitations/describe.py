"""An invitation as a screen shows it to one admin."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from app.application.context import ActorContext
from app.application.invitations.views import InvitationFilter, InvitationView, PersonAccess
from app.application.paging import Page
from app.application.permissions import Permission
from app.application.ports import UnitOfWork
from app.domain.organizations.invitations import invitation_actions, problem_of
from app.domain.setup.enums import InvitationState


def describe(actor: ActorContext, access: PersonAccess) -> InvitationView:
    failed = access.status is InvitationState.FAILED
    may_invite = Permission.USER_MANAGE in actor.permissions
    return InvitationView(
        access=access,
        problem=problem_of(access.error_class) if failed else None,
        allowed_actions=invitation_actions(access.status, is_wanted=access.is_wanted)
        if may_invite
        else (),
    )


def invitations_by_person(
    uow: UnitOfWork, actor: ActorContext, wanted: InvitationFilter, limit: int
) -> dict[UUID, InvitationView]:
    """For screens that show people of one role, or of one customer."""
    everybody = replace(wanted, include_switched_off=True)
    found = uow.invitation_views.list(Page(limit=limit), everybody, now=datetime.now(UTC))
    return {access.user_id: describe(actor, access) for access in found}
