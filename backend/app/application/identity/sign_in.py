"""From a verified Clerk session to a trusted actor (Doc 04 §3)."""

import logging
from uuid import UUID

from app.application.context import ActorContext
from app.application.identity.ports import (
    IdentityDirectory,
    Membership,
    Person,
    VerifiedSession,
)
from app.application.invitations.claim import ClaimInvitations
from app.application.permissions import permissions_for
from app.common.exceptions import (
    AccountDisabledError,
    AccountNotProvisionedError,
    OrganizationAccessDeniedError,
    OrganizationRequiredError,
    ServiceUnavailableError,
)
from app.common.types import ActionSource, ActorType
from app.domain.organizations.enums import Role, UserStatus

logger = logging.getLogger(__name__)


class IdentifyPerson:
    """Runs on every request, so a disabled person is refused at once (Doc 04 §5)."""

    def __init__(self, directory: IdentityDirectory, claim: ClaimInvitations) -> None:
        self._directory = directory
        self._claim = claim

    def execute(
        self,
        session: VerifiedSession,
        *,
        request_id: str | None,
        accept_new_invitations: bool = False,
    ) -> Person:
        """``accept_new_invitations`` also lets a known person join another organization."""
        person = self._directory.find_person(session.clerk_user_id)
        if person is None:
            self._claim.execute(session.clerk_user_id, request_id=request_id)
            person = self._directory.find_person(session.clerk_user_id)
        elif (
            accept_new_invitations
            and person.status is UserStatus.ACTIVE
            and self._directory.has_claimable_invitation(person.user_id)
        ):
            person = self._join_more_organizations(person, request_id)

        if person is None:
            raise AccountNotProvisionedError()
        if person.status is UserStatus.DISABLED:
            raise AccountDisabledError()
        if person.status is not UserStatus.ACTIVE:
            raise AccountNotProvisionedError()
        return person

    def _join_more_organizations(self, person: Person, request_id: str | None) -> Person | None:
        try:
            self._claim.execute(person.clerk_user_id, request_id=request_id)
        except ServiceUnavailableError:
            # They can still work in the organizations they already have.
            logger.warning("could not check new invitations")
            return person
        return self._directory.find_person(person.clerk_user_id)


def roles_in(membership: Membership) -> frozenset[Role]:
    """The staff role, and the customer role for anyone with access to a customer account."""
    roles = {Role(membership.staff_role)} if membership.staff_role is not None else set[Role]()
    if membership.customer_accounts:
        roles.add(Role.CUSTOMER)
    return frozenset(roles)


def choose_membership(person: Person, requested: str | None) -> Membership | None:
    """Apply ``X-Organization-Id``. It selects one of the person's own memberships, or nothing.

    None means that there are several and none was requested.
    """
    if requested is not None:
        for membership in person.memberships:
            if requested.strip().lower() == str(membership.organization_id):
                return membership
        raise OrganizationAccessDeniedError()
    if not person.memberships:
        raise OrganizationAccessDeniedError()
    return person.memberships[0] if len(person.memberships) == 1 else None


def build_actor(
    person: Person, requested_organization: str | None, *, request_id: str | None
) -> ActorContext:
    membership = choose_membership(person, requested_organization)
    if membership is None:
        raise OrganizationRequiredError()
    roles = roles_in(membership)
    return ActorContext(
        actor_type=ActorType.USER,
        user_id=person.user_id,
        clerk_user_id=person.clerk_user_id,
        organization_id=membership.organization_id,
        source=ActionSource.API,
        roles=roles,
        permissions=permissions_for(roles),
        account_ids=frozenset[UUID](account.id for account in membership.customer_accounts),
        request_id=request_id,
    )
