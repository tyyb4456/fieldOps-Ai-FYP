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


class InvitationAction(StrEnum):
    """What an admin can do now about the sign-in of one person."""

    # Not invited yet, or not in time, or it failed. Also for several people at once.
    INVITE = "invite"
    # The same invitation once more. The old link stops working.
    RESEND = "resend"
    REVOKE = "revoke"


class InviteOutcome(StrEnum):
    """What happened to one of the people that an admin invited."""

    QUEUED = "queued"
    ALREADY_PENDING = "already_pending"
    ALREADY_ACTIVE = "already_active"
    SWITCHED_OFF = "switched_off"


class InvitationProblem(StrEnum):
    """Why an invitation was not sent, as far as an admin can do something with it."""

    ADDRESS_REFUSED = "address_refused"
    # No answer, also after several attempts.
    SERVICE_UNAVAILABLE = "service_unavailable"
    # It may have arrived. Known only after a restore (ADR 0016).
    UNCLEAR = "unclear"
    REFUSED = "refused"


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
