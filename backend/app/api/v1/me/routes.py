"""What belongs to the caller (Doc 09 §4.1, §26.8). ``GET /me`` is the first call after sign-in."""

from fastapi import APIRouter

from app.api.dependencies.context import (
    CurrentActor,
    OrganizationHeader,
    PersonAtSignIn,
    RunLauncherDep,
    UnitOfWorkFactoryDep,
)
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.me.schemas import (
    CustomerAccountSummary,
    EmailSwitch,
    Me,
    OrganizationSummary,
    OwnAssetOut,
    OwnAssetPage,
    UserProfile,
)
from app.application.complaints.read import ListOwnAssets
from app.application.identity.sign_in import choose_membership, roles_in
from app.application.notifications.preferences import SwitchEmails
from app.application.permissions import permissions_for
from app.domain.organizations.enums import Role

router = APIRouter(prefix="/me", tags=["me"])


@router.get("")
def read_me(
    person: PersonAtSignIn, launcher: RunLauncherDep, organization_id: OrganizationHeader = None
) -> Me:
    """Returns only the caller's own data, so it needs a session but no permission."""
    active = choose_membership(person, organization_id)
    roles = roles_in(active) if active else frozenset[Role]()
    return Me(
        user=UserProfile(
            id=person.user_id,
            display_name=person.display_name,
            email=person.email,
            emails_enabled=person.emails_enabled,
        ),
        organizations=[
            OrganizationSummary(
                id=membership.organization_id,
                name=membership.organization_name,
                roles=sorted(roles_in(membership)),
            )
            for membership in person.memberships
        ],
        active_organization_id=active.organization_id if active else None,
        roles=sorted(roles),
        permissions=sorted(permissions_for(roles)),
        customer_accounts=[
            CustomerAccountSummary(id=account.id, name=account.name)
            for account in (active.customer_accounts if active else ())
        ],
        technician_profile_id=active.technician_profile_id if active else None,
        chat_areas=sorted(roles & launcher.roles),
    )


@router.get("/assets")
def list_my_assets(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> OwnAssetPage:
    """The equipment a customer can report a problem with, ordered by type."""
    rows = ListOwnAssets(uow).execute(
        actor, text=q, after_id=decode_cursor(cursor), limit=limit + 1
    )
    page = rows[:limit]
    return OwnAssetPage(
        items=[OwnAssetOut.model_validate(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )


@router.put("/email-notifications")
def switch_email_notifications(
    body: EmailSwitch, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> EmailSwitch:
    """For all roles and organizations of the person. Invitations are not meant."""
    SwitchEmails(uow).execute(actor, enabled=body.enabled)
    return body
