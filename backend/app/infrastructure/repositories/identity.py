"""People, memberships, and invitations."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.identity.ports import (
    CustomerAccountRef,
    InvitationRef,
    Membership,
    Person,
)
from app.application.organizations.ports import InvitationDelivery, Member
from app.common.exceptions import AccountDisabledError, NotFoundError
from app.domain.organizations.enums import (
    InvitationStatus,
    MembershipStatus,
    OrganizationStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.domain.organizations.rules import ClaimState
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    CustomerAccount,
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    TechnicianAssignment,
    TechnicianProfile,
    User,
    UserInvitation,
    WorkOrder,
)


class SqlIdentityDirectory:
    """Implements ``app.application.identity.ports.IdentityDirectory``.

    The only code that reads tenant tables without an organization. Each query is limited
    to one person, one email address, or one invitation instead.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @contextmanager
    def _read(self) -> Iterator[Session]:
        try:
            with self._session_factory() as session:
                yield session
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise

    def find_person(self, clerk_user_id: str) -> Person | None:
        with self._read() as session:
            user = session.scalars(
                select(User).where(User.clerk_user_id == clerk_user_id)
            ).one_or_none()
            if user is None:
                return None
            return Person(
                user_id=user.id,
                clerk_user_id=clerk_user_id,
                display_name=user.display_name,
                email=user.email,
                status=user.status,
                memberships=_active_memberships(session, user.id),
            )

    def claimable_invitations(self, email: str) -> Sequence[InvitationRef]:
        return self._claimable(UserInvitation.email == email)

    def has_claimable_invitation(self, user_id: UUID) -> bool:
        return bool(self._claimable(UserInvitation.user_id == user_id))

    def find_invitation(self, invitation_id: UUID) -> InvitationRef | None:
        with self._read() as session:
            row = session.get(UserInvitation, invitation_id)
            return None if row is None else _reference(row)

    def _claimable(self, whose: ColumnElement[bool]) -> Sequence[InvitationRef]:
        with self._read() as session:
            rows = session.scalars(
                select(UserInvitation)
                .join(Organization, Organization.id == UserInvitation.organization_id)
                .where(
                    whose,
                    UserInvitation.status == InvitationStatus.SENT,
                    UserInvitation.expires_at > datetime.now(UTC),
                    Organization.status == OrganizationStatus.ACTIVE,
                )
                .order_by(UserInvitation.created_at, UserInvitation.id)
            )
            return [_reference(row) for row in rows]


def _reference(row: UserInvitation) -> InvitationRef:
    return InvitationRef(id=row.id, organization_id=row.organization_id, user_id=row.user_id)


def _active_memberships(session: Session, user_id: UUID) -> tuple[Membership, ...]:
    """Inactive organizations, memberships, and account access are left out."""
    names: dict[UUID, str] = {}
    staff: dict[UUID, StaffRole] = {}
    accounts: dict[UUID, list[CustomerAccountRef]] = {}

    for organization_id, name, role in session.execute(
        select(Organization.id, Organization.name, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(
            OrganizationMember.user_id == user_id,
            OrganizationMember.status == MembershipStatus.ACTIVE,
            Organization.status == OrganizationStatus.ACTIVE,
        )
    ):
        names[organization_id] = name
        staff[organization_id] = role

    for organization_id, name, account_id, account_name in session.execute(
        select(Organization.id, Organization.name, CustomerAccount.id, CustomerAccount.name)
        .join(CustomerAccount, CustomerAccount.organization_id == Organization.id)
        .join(
            CustomerAccountMember, CustomerAccountMember.customer_account_id == CustomerAccount.id
        )
        .where(
            CustomerAccountMember.user_id == user_id,
            CustomerAccountMember.status == MembershipStatus.ACTIVE,
            Organization.status == OrganizationStatus.ACTIVE,
        )
        .order_by(CustomerAccount.name, CustomerAccount.id)
    ):
        names[organization_id] = name
        accounts.setdefault(organization_id, []).append(
            CustomerAccountRef(id=account_id, name=account_name)
        )

    profiles = {
        organization_id: profile_id
        for organization_id, profile_id in session.execute(
            select(TechnicianProfile.organization_id, TechnicianProfile.id).where(
                TechnicianProfile.user_id == user_id
            )
        )
    }
    return tuple(
        Membership(
            organization_id=organization_id,
            organization_name=name,
            staff_role=staff.get(organization_id),
            technician_profile_id=profiles.get(organization_id)
            if staff.get(organization_id) is StaffRole.TECHNICIAN
            else None,
            customer_accounts=tuple(accounts.get(organization_id, ())),
        )
        for organization_id, name in sorted(names.items(), key=lambda item: (item[1], item[0]))
    )


class SqlMemberRepository:
    """Implements ``app.application.organizations.ports.MemberRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def _query(self) -> Select[OrganizationMember, User]:
        return (
            select(OrganizationMember, User)
            .join(User, User.id == OrganizationMember.user_id)
            .where(OrganizationMember.organization_id == self._organization_id)
        )

    def list(self, *, after_id: UUID | None, limit: int) -> Sequence[Member]:
        statement = self._query().order_by(OrganizationMember.id).limit(limit)
        if after_id is not None:
            statement = statement.where(OrganizationMember.id > after_id)
        return [_member(member, user) for member, user in self._session.execute(statement)]

    def lock(self, member_id: UUID) -> Member:
        # The organization row is the lock for all membership changes. "NO KEY UPDATE" does
        # not block inserts elsewhere that point to the organization.
        self._session.execute(
            select(Organization.id)
            .where(Organization.id == self._organization_id)
            .with_for_update(key_share=True)
        )
        row = self._session.execute(
            self._query()
            .where(OrganizationMember.id == member_id)
            .execution_options(populate_existing=True)
        ).one_or_none()
        if row is None:
            raise NotFoundError()
        return _member(*row)

    def has_other_active_admin(self, member_id: UUID) -> bool:
        other = self._session.execute(
            self._query()
            .where(
                OrganizationMember.id != member_id,
                OrganizationMember.role == StaffRole.ADMIN,
                OrganizationMember.status == MembershipStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
            )
            .limit(1)
        ).first()
        return other is not None

    def open_work_orders(self, member_id: UUID) -> Sequence[str]:
        return self._session.scalars(
            select(WorkOrder.reference)
            .join(TechnicianAssignment, TechnicianAssignment.work_order_id == WorkOrder.id)
            .join(
                TechnicianProfile,
                TechnicianProfile.id == TechnicianAssignment.technician_profile_id,
            )
            .join(OrganizationMember, OrganizationMember.user_id == TechnicianProfile.user_id)
            .where(
                OrganizationMember.id == member_id,
                WorkOrder.organization_id == self._organization_id,
                TechnicianAssignment.status.in_(
                    (AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE)
                ),
            )
            .order_by(WorkOrder.reference)
        ).all()

    def update(self, member_id: UUID, *, role: StaffRole, status: MembershipStatus) -> Member:
        member, user = self._session.execute(
            self._query().where(OrganizationMember.id == member_id)
        ).one()
        member.role = role
        member.status = status
        self._session.flush()
        return _member(member, user)


def _member(member: OrganizationMember, user: User) -> Member:
    return Member(
        id=member.id,
        user_id=user.id,
        display_name=user.display_name,
        email=user.email,
        role=member.role,
        status=member.status,
        user_status=user.status,
        version=member.version,
    )


class SqlInvitationRepository:
    """Implements ``app.application.organizations.ports.InvitationRepository``."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_for_claim(self, invitation_id: UUID) -> ClaimState:
        invitation = self._get(invitation_id)
        # The person first: two invitations for one person then wait for each other.
        user = self._session.get_one(
            User, invitation.user_id, with_for_update=True, populate_existing=True
        )
        self._session.refresh(invitation, with_for_update=True)
        access = self._access(invitation)
        return ClaimState(
            user_id=user.id,
            invitation_status=invitation.status,
            invitation_email=invitation.email,
            expires_at=invitation.expires_at,
            user_email=user.email,
            user_status=user.status,
            clerk_user_id=user.clerk_user_id,
            membership_status=None if access is None else access.status,
        )

    def accept(self, invitation_id: UUID, *, clerk_user_id: str, now: datetime) -> None:
        invitation = self._get(invitation_id)
        user = self._session.get_one(User, invitation.user_id)
        access = self._access(invitation)
        if access is None:
            raise NotFoundError()
        user.clerk_user_id = clerk_user_id
        user.status = UserStatus.ACTIVE
        access.status = MembershipStatus.ACTIVE
        invitation.status = InvitationStatus.ACCEPTED
        invitation.accepted_at = now
        self._session.flush()

    def delivery(self, invitation_id: UUID) -> InvitationDelivery:
        invitation = self._get(invitation_id)
        user = self._session.get_one(User, invitation.user_id)
        return InvitationDelivery(
            id=invitation.id,
            email=invitation.email,
            status=invitation.status,
            expires_at=invitation.expires_at,
            user_is_linked=user.clerk_user_id is not None,
        )

    def mark_pending(self, invitation_id: UUID) -> None:
        invitation = self._get(invitation_id)
        if invitation.sent_at is not None:
            invitation.resend_count += 1
        invitation.status = InvitationStatus.PENDING_SEND
        invitation.last_error_class = None
        self._session.flush()

    def mark_sent(
        self,
        invitation_id: UUID,
        *,
        clerk_invitation_id: str | None,
        sent_at: datetime,
        expires_at: datetime,
    ) -> None:
        invitation = self._get(invitation_id)
        invitation.status = InvitationStatus.SENT
        invitation.clerk_invitation_id = clerk_invitation_id
        invitation.sent_at = sent_at
        invitation.expires_at = expires_at
        invitation.last_error_class = None
        self._session.flush()

    def mark_failed(self, invitation_id: UUID, *, error_class: str) -> None:
        invitation = self._get(invitation_id)
        invitation.status = InvitationStatus.FAILED
        invitation.last_error_class = error_class
        self._session.flush()

    def _get(self, invitation_id: UUID) -> UserInvitation:
        invitation = self._session.scalars(
            select(UserInvitation).where(UserInvitation.id == invitation_id)
        ).one_or_none()
        if invitation is None:
            raise NotFoundError()
        return invitation

    def _access(
        self, invitation: UserInvitation
    ) -> OrganizationMember | CustomerAccountMember | None:
        """What the invitation switches on: a staff membership or access to an account."""
        if invitation.role is Role.CUSTOMER:
            return self._session.scalars(
                select(CustomerAccountMember).where(
                    CustomerAccountMember.customer_account_id == invitation.customer_account_id,
                    CustomerAccountMember.user_id == invitation.user_id,
                )
            ).one_or_none()
        return self._session.scalars(
            select(OrganizationMember).where(OrganizationMember.user_id == invitation.user_id)
        ).one_or_none()


class SqlOrganizationSetup:
    """Implements ``app.application.organizations.ports.OrganizationSetup``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def name_is_taken(self, name: str) -> bool:
        statement = select(Organization.id).where(func.lower(Organization.name) == name.lower())
        return self._session.scalars(statement.limit(1)).first() is not None

    def create_organization(self, *, name: str, time_zone: str) -> None:
        self._session.add(Organization(id=self._organization_id, name=name, time_zone=time_zone))
        self._session.flush()

    def add_first_admin(self, *, email: str, display_name: str) -> UUID:
        user = self._session.scalars(select(User).where(User.email == email)).one_or_none()
        if user is None:
            user = User(email=email, display_name=display_name, status=UserStatus.INVITED)
            self._session.add(user)
            self._session.flush()
        elif user.status is UserStatus.DISABLED:
            raise AccountDisabledError()
        self._session.add(
            OrganizationMember(
                organization_id=self._organization_id,
                user_id=user.id,
                role=StaffRole.ADMIN,
                status=MembershipStatus.INVITED,
            )
        )
        invitation = UserInvitation(
            organization_id=self._organization_id,
            email=email,
            role=Role.ADMIN,
            user_id=user.id,
            status=InvitationStatus.PENDING_SEND,
        )
        self._session.add(invitation)
        self._session.flush()
        return invitation.id
