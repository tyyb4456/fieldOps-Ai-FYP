"""What can be done with an invitation, and why one failed (Doc 04 §5, ADR 0008)."""

from datetime import datetime

from app.domain.organizations.enums import (
    InvitationAction,
    InvitationProblem,
    InvitationStatus,
)
from app.domain.setup.enums import InvitationState

# Our own error class, when the provider gave no answer after several attempts.
SERVICE_UNAVAILABLE = "service_unavailable"
# It was waiting when the backup was made, and may have been sent since then (ADR 0016).
AFTER_RESTORE = "after_restore"
_ABOUT_THE_ADDRESS = frozenset(
    {"form_param_format_invalid", "form_email_address_blocked", "invalid_email_address"}
)

_ACTIONS: dict[InvitationState, tuple[InvitationAction, ...]] = {
    InvitationState.NOT_INVITED: (InvitationAction.INVITE,),
    InvitationState.REVOKED: (InvitationAction.INVITE,),
    InvitationState.EXPIRED: (InvitationAction.INVITE, InvitationAction.RESEND),
    InvitationState.FAILED: (InvitationAction.INVITE, InvitationAction.RESEND),
    InvitationState.SENT: (InvitationAction.RESEND, InvitationAction.REVOKE),
    InvitationState.PENDING_SEND: (InvitationAction.REVOKE,),
    InvitationState.ACCEPTED: (),
}


def invitation_state(
    status: InvitationStatus, expires_at: datetime | None, *, now: datetime
) -> InvitationState:
    """An invitation that was not used in time has expired, also before a task marks it."""
    if status is InvitationStatus.SENT and (expires_at is None or expires_at <= now):
        return InvitationState.EXPIRED
    return InvitationState(status.value)


def invitation_actions(
    state: InvitationState, *, is_wanted: bool = True
) -> tuple[InvitationAction, ...]:
    """``is_wanted`` is false when the person was switched off: nothing is sent to them, but
    an invitation that is on its way can be taken back."""
    actions = _ACTIONS[state]
    if is_wanted:
        return actions
    return tuple(action for action in actions if action is InvitationAction.REVOKE)


def problem_of(error_class: str | None) -> InvitationProblem | None:
    if error_class is None:
        return None
    if error_class == SERVICE_UNAVAILABLE:
        return InvitationProblem.SERVICE_UNAVAILABLE
    if error_class == AFTER_RESTORE:
        return InvitationProblem.UNCLEAR
    if error_class in _ABOUT_THE_ADDRESS:
        return InvitationProblem.ADDRESS_REFUSED
    return InvitationProblem.REFUSED
