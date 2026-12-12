"""Organizations, people, and customer accounts (Doc 03 §4.0 to §4.2, §4.17)."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.organizations.enums import (
    CustomerAccountStatus,
    MembershipStatus,
    OrganizationStatus,
    StaffRole,
    UserStatus,
)
from app.domain.technicians.enums import TechnicianStatus
from app.infrastructure.database.base import (
    Base,
    IdMixin,
    JsonObject,
    TenantMixin,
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


class OrganizationMember(IdMixin, TenantMixin, TimestampMixin, Base):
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


class CustomerAccount(IdMixin, TenantMixin, VersionMixin, TimestampMixin, Base):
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


class CustomerAccountMember(IdMixin, TenantMixin, TimestampMixin, Base):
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


class TechnicianProfile(IdMixin, TenantMixin, VersionMixin, TimestampMixin, Base):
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
