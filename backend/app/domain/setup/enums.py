from enum import StrEnum


class InvitationState(StrEnum):
    """How far a person is on the way to their first sign-in. ``InvitationStatus`` is about one
    invitation; this also covers people who never had one."""

    NOT_INVITED = "not_invited"
    PENDING_SEND = "pending_send"
    SENT = "sent"
    ACCEPTED = "accepted"
    EXPIRED = "expired"
    REVOKED = "revoked"
    FAILED = "failed"


class SetupWarning(StrEnum):
    """What is missing on a technician. They can be saved like this, but get no or few jobs."""

    NO_SKILLS = "no_skills"
    NO_WORK_HOURS = "no_work_hours"
    # Only when the organization uses regions.
    NO_REGIONS = "no_regions"
    # Expired, or close to it.
    SKILL_EXPIRING = "skill_expiring"


class CustomerGap(StrEnum):
    NO_CONTACTS = "no_contacts"
    NO_ASSETS = "no_assets"
