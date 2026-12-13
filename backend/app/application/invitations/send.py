"""Asks Clerk to email an invitation (Doc 04 §5, Doc 08 §14.2).

In Phase 2 only the operator commands use it. Phase 4.5 calls it from a worker.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.application.context import ActorContext
from app.application.identity.ports import IdentityDirectory, IdentityProvider
from app.application.organizations.ports import InvitationDelivery
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import (
    IdentityProviderRejectedError,
    InvitationNotOpenError,
    NotFoundError,
)
from app.common.types import ActionSource, ActorType, AuditOutcome
from app.domain.organizations.enums import InvitationStatus


def _can_be_sent(invitation: InvitationDelivery, now: datetime) -> bool:
    if invitation.status is InvitationStatus.SENT:
        return invitation.expires_at is not None and invitation.expires_at <= now
    return invitation.status in (
        InvitationStatus.PENDING_SEND,
        InvitationStatus.FAILED,
        InvitationStatus.EXPIRED,
    )


class SendInvitation:
    """Safe to run again after any failure.

    If the outcome of an earlier attempt is unknown, Clerk is asked first whether it already
    has this invitation, so nobody gets two emails. The steps before and after the call to
    Clerk are separate transactions.

    It needs no permission because only the system calls it. The use case that lets an admin
    invite someone (Phase 4.5) checks ``user:manage``.
    """

    def __init__(
        self,
        directory: IdentityDirectory,
        provider: IdentityProvider,
        open_unit_of_work: UnitOfWorkFactory,
        *,
        redirect_url: str,
        expiry_days: int,
        source: ActionSource,
    ) -> None:
        self._directory = directory
        self._provider = provider
        self._open_unit_of_work = open_unit_of_work
        self._redirect_url = redirect_url
        self._expiry_days = expiry_days
        self._source = source

    def execute(self, invitation_id: UUID) -> None:
        reference = self._directory.find_invitation(invitation_id)
        if reference is None:
            raise NotFoundError()
        actor = ActorContext(
            actor_type=ActorType.SYSTEM,
            organization_id=reference.organization_id,
            source=self._source,
        )
        with self._open_unit_of_work(actor) as uow:
            invitation = uow.invitations.delivery(invitation_id)
            if not _can_be_sent(invitation, datetime.now(UTC)):
                raise InvitationNotOpenError(details={"current_status": invitation.status})
            if invitation.status is not InvitationStatus.PENDING_SEND:
                uow.invitations.mark_pending(invitation_id)
                uow.commit()

        try:
            clerk_invitation_id = self._deliver(invitation)
        except IdentityProviderRejectedError as error:
            error_class = str(error.details.get("error_class", "rejected"))
            with self._open_unit_of_work(actor) as uow:
                uow.invitations.mark_failed(invitation_id, error_class=error_class)
                uow.audit.record(
                    action="invitation.sent",
                    resource_type="user_invitation",
                    resource_id=invitation_id,
                    outcome=AuditOutcome.FAILED,
                    reason=error_class,
                )
                uow.commit()
            raise

        now = datetime.now(UTC)
        with self._open_unit_of_work(actor) as uow:
            uow.invitations.mark_sent(
                invitation_id,
                clerk_invitation_id=clerk_invitation_id,
                sent_at=now,
                expires_at=now + timedelta(days=self._expiry_days),
            )
            uow.audit.record(
                action="invitation.sent",
                resource_type="user_invitation",
                resource_id=invitation_id,
            )
            uow.commit()

    def _deliver(self, invitation: InvitationDelivery) -> str | None:
        if invitation.user_is_linked:
            return None  # They already sign in, and accept it at their next ``GET /me``.
        existing = self._provider.find_open_invitation(
            email=invitation.email, reference=invitation.id
        )
        return existing or self._provider.create_invitation(
            email=invitation.email,
            reference=invitation.id,
            redirect_url=self._redirect_url,
            expires_in_days=self._expiry_days,
        )
