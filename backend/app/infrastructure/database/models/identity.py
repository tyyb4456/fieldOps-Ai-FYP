"""Organizations, people, and customer accounts (Doc 03 §4.0 to §4.2, §4.17)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.organizations.enums import (
    CustomerAccountStatus,
    InvitationStatus,
    MembershipStatus,
    OrganizationStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.domain.technicians.enums import TechnicianStatus
from app.infrastructure.database.base import (
    Base,
    IdMixin,
    JsonObject,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class Organization(IdMixin, TimestampMixin, Base):
    """The tenant: a service company."""

    __tablename__ = "organizations"

    name: Mapped[str]
    status: Mapped[OrganizationStatus] = mapped_column(
        enum_type(OrganizationStatus, "status"), default=OrganizationStatus.ACTIVE
    )
    time_zone: Mapped[str] = mapped_column(default="UTC", server_default="UTC")
    settings: Mapped[JsonObject] = mapped_column(default=dict, server_default=text("'{}'"))


class User(IdMixin, TimestampMixin, Base):
    """A person. Not tenant-scoped: one person can belong to several organizations."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(btrim(email))", name="email_normalized"),)

    # Set at the first sign-in (Doc 04 §5).
    clerk_user_id: Mapped[str | None] = mapped_column(unique=True)
    email: Mapped[str] = mapped_column(unique=True)
    display_name: Mapped[str]
    phone: Mapped[str | None]
    status: Mapped[UserStatus] = mapped_column(
        enum_type(UserStatus, "status"), default=UserStatus.INVITED
    )
    # What they are notified of also comes by email. Invitations always do.
    emails_enabled: Mapped[bool] = mapped_column(default=True, server_default=text("true"))


class OrganizationMember(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "organization_members"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id"),
        Index(None, "user_id"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[StaffRole] = mapped_column(enum_type(StaffRole, "role"))
    status: Mapped[MembershipStatus] = mapped_column(
        enum_type(MembershipStatus, "status"), default=MembershipStatus.INVITED
    )


class CustomerAccount(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "customer_accounts"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "account_ref"),
    )

    account_ref: Mapped[str]
    name: Mapped[str]
    contact_email: Mapped[str | None]
    contact_phone: Mapped[str | None]
    address: Mapped[str | None]
    status: Mapped[CustomerAccountStatus] = mapped_column(
        enum_type(CustomerAccountStatus, "status"), default=CustomerAccountStatus.ACTIVE
    )


class CustomerAccountMember(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "customer_account_members"
    __table_args__ = (
        UniqueConstraint("customer_account_id", "user_id"),
        tenant_fk("customer_account_members", "customer_account_id", "customer_accounts"),
        Index(None, "user_id"),
    )

    customer_account_id: Mapped[UUID]
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[MembershipStatus] = mapped_column(
        enum_type(MembershipStatus, "status"), default=MembershipStatus.INVITED
    )


class TechnicianProfile(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "technician_profiles"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "user_id"),
        UniqueConstraint("organization_id", "employee_ref"),
        CheckConstraint("max_active_jobs > 0", name="max_active_jobs_positive"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    employee_ref: Mapped[str | None]
    # NULL means "use the organization's value".
    time_zone: Mapped[str | None]
    max_active_jobs: Mapped[int | None]
    status: Mapped[TechnicianStatus] = mapped_column(
        enum_type(TechnicianStatus, "status"), default=TechnicianStatus.ACTIVE
    )


class UserInvitation(TimestampMixin, TenantBase):
    """Lets one person sign in for the first time (Doc 04 §5).

    The person, and their membership or profile, already exist when this row is created.
    """

    __tablename__ = "user_invitations"
    __table_args__ = (
        tenant_fk("user_invitations", "technician_profile_id", "technician_profiles"),
        tenant_fk("user_invitations", "customer_account_id", "customer_accounts"),
        CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        CheckConstraint(
            "(role = 'technician') = (technician_profile_id IS NOT NULL)"
            " AND (role = 'customer') = (customer_account_id IS NOT NULL)",
            name="target_matches_role",
        ),
        CheckConstraint(
            "status <> 'sent' OR (sent_at IS NOT NULL AND expires_at IS NOT NULL)",
            name="sent_has_times",
        ),
        CheckConstraint(
            "(status = 'accepted') = (accepted_at IS NOT NULL)", name="accepted_has_time"
        ),
        CheckConstraint("resend_count >= 0", name="resend_count_not_negative"),
        CheckConstraint("(claimed_by IS NULL) = (claimed_until IS NULL)", name="claim_is_complete"),
        # One open invitation per person, role, and target (Doc 03 §4.17).
        Index(
            "uq_user_invitations_open",
            "organization_id",
            "email",
            "role",
            "technician_profile_id",
            "customer_account_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("status IN ('pending_send', 'sent')"),
        ),
        # The first sign-in looks invitations up by email, across organizations.
        Index(None, "email"),
        Index(None, "user_id"),
    )

    email: Mapped[str]
    role: Mapped[Role] = mapped_column(enum_type(Role, "role"))
    technician_profile_id: Mapped[UUID | None]
    customer_account_id: Mapped[UUID | None]
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[InvitationStatus] = mapped_column(
        enum_type(InvitationStatus, "status"), default=InvitationStatus.PENDING_SEND
    )
    # NULL for the first admin, who is invited by the bootstrap command.
    invited_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    clerk_invitation_id: Mapped[str | None]
    sent_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]
    accepted_at: Mapped[datetime | None]
    last_error_class: Mapped[str | None]
    # How often it was asked for again. Clerk also gets this number, so an invitation from an
    # earlier time is not mistaken for this one.
    resend_count: Mapped[int] = mapped_column(default=0)
    # The worker that is sending it at this moment.
    claimed_by: Mapped[str | None]
    claimed_until: Mapped[datetime | None]
