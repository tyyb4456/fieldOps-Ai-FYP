"""Invitations: who can sign in, and who still needs an email (Doc 09 §26.5)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.setup.schemas import (
    InvitationOut,
    InvitationPage,
    InvitationSaved,
    InviteBody,
    InviteResult,
    InviteResults,
)
from app.application.invitations.manage import (
    InviteUsers,
    ListInvitations,
    ResendInvitation,
    RevokeInvitation,
)
from app.application.invitations.views import InvitationFilter
from app.application.paging import Page
from app.domain.organizations.enums import Role
from app.domain.setup.enums import InvitationState

router = APIRouter(prefix="/admin/invitations", tags=["setup"])


def _per_hour(request: Request) -> int:
    limit: int = request.app.state.settings.invitations_per_hour
    return limit


PerHour = Annotated[int, Depends(_per_hour)]


@router.get("")
def list_invitations(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    states: Annotated[
        list[InvitationState] | None,
        Query(alias="status", max_length=len(InvitationState), description="Any of these."),
    ] = None,
    role: Role | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> InvitationPage:
    """Everybody who was added, also before they are invited. Ordered by name."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    views = ListInvitations(uow).execute(
        actor, page, InvitationFilter(states=states or (), role=role)
    )
    return InvitationPage(
        items=[InvitationOut.of(view) for view in views[:limit]],
        next_cursor=next_cursor([view.access for view in views], limit),
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def invite_people(
    body: InviteBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> InviteResults:
    """The emails go out afterwards. Also sends failed and expired invitations again."""
    outcomes = InviteUsers(uow, per_hour=per_hour).execute(
        actor, body.user_ids, idempotency_key=idempotency_key
    )
    return InviteResults(
        results=[
            InviteResult(user_id=user_id, outcome=outcomes[user_id])
            for user_id in dict.fromkeys(body.user_ids)
        ]
    )


@router.post("/{invitation_id}/resend", status_code=status.HTTP_202_ACCEPTED)
def resend_invitation(
    invitation_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    per_hour: PerHour,
    idempotency_key: IdempotencyKey,
) -> InvitationSaved:
    """The old link stops working, also if it has not expired."""
    ResendInvitation(uow, per_hour=per_hour).execute(
        actor, invitation_id, idempotency_key=idempotency_key
    )
    return InvitationSaved(invitation_id=invitation_id)


@router.post("/{invitation_id}/revoke")
def revoke_invitation(
    invitation_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> InvitationSaved:
    """The person can no longer use it. They can be invited again."""
    RevokeInvitation(uow).execute(actor, invitation_id, idempotency_key=idempotency_key)
    return InvitationSaved(invitation_id=invitation_id)
