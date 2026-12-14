"""Rules for invitations and staff memberships (Doc 04 §5, §12)."""

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.organizations.enums import (
    InvitationStatus,
    MembershipStatus,
    StaffRole,
    UserStatus,
)

# New and resent invitations of one organization, unless the settings say otherwise.
INVITATIONS_PER_HOUR = 500

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def looks_like_email(email: str) -> bool:
    """Catches typing mistakes. Whether the address is real is proven by the invitation."""
    return _EMAIL.fullmatch(email) is not None


@dataclass(frozen=True, slots=True, kw_only=True)
class ClaimState:
    """An invitation and the person it is for, read under a lock."""

    user_id: UUID
    invitation_status: InvitationStatus
    invitation_email: str
    expires_at: datetime | None
    user_email: str
    user_status: UserStatus
    clerk_user_id: str | None
    # None when the membership or account access no longer exists.
    membership_status: MembershipStatus | None


def claim_refusal(
    state: ClaimState, *, clerk_user_id: str, verified_email: str, now: datetime
) -> str | None:
    """Why this Clerk account may not accept this invitation. None means it may.

    The result is a fixed word for the log. The person only sees "not provisioned".
    """
    if state.invitation_status is not InvitationStatus.SENT:
        return f"invitation_{state.invitation_status.value}"
    if state.expires_at is None or state.expires_at <= now:
        return "invitation_expired"
    if not state.invitation_email == state.user_email == verified_email:
        return "email_mismatch"
    if state.clerk_user_id not in (None, clerk_user_id):
        return "linked_to_another_clerk_user"
    if state.user_status is UserStatus.DISABLED:
        return "user_disabled"
    if state.membership_status not in (MembershipStatus.INVITED, MembershipStatus.ACTIVE):
        # An admin removed the person after inviting them.
        return "membership_not_open"
    return None


def is_active_admin(role: StaffRole, status: MembershipStatus) -> bool:
    return role is StaffRole.ADMIN and status is MembershipStatus.ACTIVE


def is_active_technician(role: StaffRole, status: MembershipStatus) -> bool:
    return role is StaffRole.TECHNICIAN and status is MembershipStatus.ACTIVE
