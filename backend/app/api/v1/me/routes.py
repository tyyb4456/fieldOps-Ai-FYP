"""``GET /me``: the first call after sign-in (Doc 09 §4.1)."""

from fastapi import APIRouter

from app.api.dependencies.context import OrganizationHeader, PersonAtSignIn
from app.api.v1.me.schemas import (
    CustomerAccountSummary,
    Me,
    OrganizationSummary,
    UserProfile,
)
from app.application.identity.sign_in import choose_membership, roles_in
from app.application.permissions import permissions_for
from app.domain.organizations.enums import Role

router = APIRouter(prefix="/me", tags=["me"])


@router.get("")
def read_me(person: PersonAtSignIn, organization_id: OrganizationHeader = None) -> Me:
    """Returns only the caller's own data, so it needs a session but no permission."""
    active = choose_membership(person, organization_id)
    roles = roles_in(active) if active else frozenset[Role]()
    return Me(
        user=UserProfile(id=person.user_id, display_name=person.display_name, email=person.email),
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
    )
