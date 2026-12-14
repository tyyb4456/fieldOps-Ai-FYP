"""The people of one organization and how far each is on the way to their first sign-in."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    String,
    Uuid,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.orm import Session

from app.application.invitations.views import InvitationFilter, PersonAccess
from app.application.paging import Page
from app.domain.organizations.enums import (
    CustomerAccountStatus,
    InvitationStatus,
    MembershipStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.domain.setup.enums import InvitationState
from app.domain.technicians.enums import TechnicianStatus
from app.infrastructure.database.models import (
    CustomerAccount,
    CustomerAccountMember,
    OrganizationMember,
    TechnicianProfile,
    User,
    UserInvitation,
)
from app.infrastructure.repositories.setup_views import contains, next_rows


class SqlInvitationViews:
    """Implements ``app.application.invitations.views.InvitationViews``.

    The list and the numbers of the setup status come from the same query, so a link from the
    setup status shows exactly the people that were counted.
    """

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def list(
        self, page: Page, wanted: InvitationFilter, *, now: datetime
    ) -> Sequence[PersonAccess]:
        people = self._people(now)
        c = people.c
        statement = next_rows(select(*c), page, (c.sort_name, c.id))
        statement = statement.where(*contains(page.text, c.name, c.email, c.customer_name))
        if not wanted.include_switched_off:
            statement = statement.where(or_(c.is_wanted, c.state == InvitationState.SENT.value))
        if wanted.states:
            statement = statement.where(c.state.in_([state.value for state in wanted.states]))
        if wanted.role is not None:
            statement = statement.where(c.role == wanted.role.value)
        if wanted.customer_id is not None:
            statement = statement.where(c.customer_account_id == wanted.customer_id)
        if wanted.user_ids is not None:
            statement = statement.where(c.user_id.in_(wanted.user_ids))
        return [_access(row) for row in self._session.execute(statement)]

    def waiting_people(self, *, now: datetime) -> Mapping[InvitationState, int]:
        c = self._people(now).c
        rows = self._session.execute(
            select(c.state, func.count())
            .where(c.is_wanted, c.membership_status == MembershipStatus.INVITED.value)
            .group_by(c.state)
        )
        return {InvitationState(state): count for state, count in rows}

    def _people(self, now: datetime) -> Any:
        access = self._places()
        # The latest one for this person in this place.
        latest = (
            select(
                UserInvitation.id,
                cast(UserInvitation.status, String).label("status"),
                UserInvitation.sent_at,
                UserInvitation.expires_at,
                UserInvitation.last_error_class,
            )
            .where(
                UserInvitation.organization_id == self._organization_id,
                UserInvitation.user_id == access.c.user_id,
                cast(UserInvitation.role, String) == access.c.role,
                UserInvitation.technician_profile_id.is_not_distinct_from(access.c.technician_id),
                UserInvitation.customer_account_id.is_not_distinct_from(
                    access.c.customer_account_id
                ),
            )
            .order_by(UserInvitation.created_at.desc(), UserInvitation.id.desc())
            .limit(1)
            .lateral("latest")
        )
        # As ``domain.organizations.invitations.invitation_state`` says it for one record.
        state = case(
            # Some people are active without an invitation, such as those of the demo data.
            (
                access.c.membership_status == MembershipStatus.ACTIVE.value,
                literal(InvitationState.ACCEPTED.value),
            ),
            (
                and_(
                    latest.c.status == InvitationStatus.SENT.value,
                    latest.c.expires_at <= now,
                ),
                literal(InvitationState.EXPIRED.value),
            ),
            else_=func.coalesce(latest.c.status, literal(InvitationState.NOT_INVITED.value)),
        )
        return (
            select(
                access.c.id,
                access.c.user_id,
                access.c.role,
                access.c.technician_id,
                access.c.customer_account_id,
                access.c.customer_name,
                access.c.membership_status,
                and_(access.c.in_use, User.status != UserStatus.DISABLED).label("is_wanted"),
                User.display_name.label("name"),
                func.lower(User.display_name).label("sort_name"),
                User.email,
                state.label("state"),
                latest.c.id.label("invitation_id"),
                latest.c.sent_at,
                latest.c.expires_at,
                latest.c.last_error_class,
            )
            .select_from(access)
            .join(User, User.id == access.c.user_id)
            .outerjoin(latest, true())
            .subquery("people")
        )

    def _places(self) -> Any:
        staff = (
            select(
                OrganizationMember.id,
                OrganizationMember.user_id,
                cast(OrganizationMember.role, String).label("role"),
                case((OrganizationMember.role == StaffRole.TECHNICIAN, TechnicianProfile.id)).label(
                    "technician_id"
                ),
                cast(null(), Uuid).label("customer_account_id"),
                cast(null(), String).label("customer_name"),
                cast(OrganizationMember.status, String).label("membership_status"),
                and_(
                    OrganizationMember.status != MembershipStatus.INACTIVE,
                    or_(
                        OrganizationMember.role != StaffRole.TECHNICIAN,
                        TechnicianProfile.status == TechnicianStatus.ACTIVE,
                    ),
                ).label("in_use"),
            )
            .outerjoin(
                TechnicianProfile,
                and_(
                    TechnicianProfile.organization_id == OrganizationMember.organization_id,
                    TechnicianProfile.user_id == OrganizationMember.user_id,
                ),
            )
            .where(
                OrganizationMember.organization_id == self._organization_id,
                # Without a profile they are no technician yet, and cannot be invited as one.
                or_(
                    OrganizationMember.role != StaffRole.TECHNICIAN,
                    TechnicianProfile.id.is_not(None),
                ),
            )
        )
        contacts = (
            select(
                CustomerAccountMember.id,
                CustomerAccountMember.user_id,
                literal(Role.CUSTOMER.value),
                cast(null(), Uuid),
                CustomerAccountMember.customer_account_id,
                CustomerAccount.name,
                cast(CustomerAccountMember.status, String),
                and_(
                    CustomerAccountMember.status != MembershipStatus.INACTIVE,
                    CustomerAccount.status == CustomerAccountStatus.ACTIVE,
                ),
            )
            .join(CustomerAccount, CustomerAccount.id == CustomerAccountMember.customer_account_id)
            .where(CustomerAccountMember.organization_id == self._organization_id)
        )
        return union_all(staff, contacts).subquery("access")


def _access(row: Any) -> PersonAccess:
    return PersonAccess(
        id=row.id,
        user_id=row.user_id,
        name=row.name,
        email=row.email,
        role=Role(row.role),
        technician_id=row.technician_id,
        customer_account_id=row.customer_account_id,
        customer_name=row.customer_name,
        is_wanted=row.is_wanted,
        status=InvitationState(row.state),
        invitation_id=row.invitation_id,
        sent_at=row.sent_at,
        expires_at=row.expires_at,
        error_class=row.last_error_class,
    )
