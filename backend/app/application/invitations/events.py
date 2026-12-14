"""The events that make a worker talk to Clerk about an invitation (Doc 08 §14.2)."""

from datetime import timedelta
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.common.types import ActionSource, ActorType

# How events and the audit log call the record.
INVITATION = "user_invitation"
# In the audit log for every new or resent invitation. The limit per hour counts these.
INVITATION_REQUESTED = "invitation.requested"

SEND_EVENT = "InvitationRequested"
REVOKE_EVENT = "InvitationRevoked"


def ask_worker(
    uow: UnitOfWork,
    event_type: str,
    invitation_id: UUID,
    *,
    attempt: int = 1,
    delay: timedelta = timedelta(0),
) -> None:
    uow.outbox.add(
        event_type=event_type,
        aggregate_type=INVITATION,
        aggregate_id=invitation_id,
        payload={"invitation_id": str(invitation_id), "attempt": attempt},
        delay=delay,
    )


def invitation_worker(
    organization_id: UUID, *, source: ActionSource = ActionSource.WORKER
) -> ActorContext:
    """Without any permission: it can only do what the invitation use cases do by themselves."""
    return ActorContext(actor_type=ActorType.SYSTEM, organization_id=organization_id, source=source)
