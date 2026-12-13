"""Organization, user, and membership values (Doc 03 §4.0, §4.17, ADR 0004)."""

from enum import StrEnum


class OrganizationStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class UserStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DISABLED = "disabled"


class MembershipStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    INACTIVE = "inactive"


class InvitationStatus(StrEnum):
    PENDING_SEND = "pending_send"
    SENT = "sent"
    ACCEPTED = "accepted"
    EXPIRED = "expired"
    REVOKED = "revoked"
    FAILED = "failed"


class StaffRole(StrEnum):
    """Roles stored on ``organization_members``. The customer role comes from
    ``customer_account_members`` instead (Doc 04 §6)."""

    ADMIN = "admin"
    TECHNICIAN = "technician"


class Role(StrEnum):
    """Every effective role an actor can have."""

    CUSTOMER = "customer"
    TECHNICIAN = "technician"
    ADMIN = "admin"


class CustomerAccountStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
