"""Asks Clerk to email an invitation (Doc 04 §5, Doc 08 §14.2)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.application.identity.ports import IdentityDirectory, IdentityProvider
from app.application.invitations.events import (
    INVITATION,
    REVOKE_EVENT,
    ask_worker,
    invitation_worker,
)
from app.application.organizations.ports import InvitationRecord
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import (
    IdentityProviderRejectedError,
    InvitationNotOpenError,
    NotFoundError,
    OperationInProgressError,
    ServiceUnavailableError,
)
from app.common.types import ActionSource, AuditOutcome
from app.domain.organizations.enums import InvitationStatus
from app.domain.organizations.invitations import invitation_state
from app.domain.setup.enums import InvitationState

# Longer than all calls to Clerk together can take.
CLAIM_TIME = timedelta(minutes=2)


class SendInvitation:
    """Safe to run again after any failure, and by two workers at once.

    Whoever sends it first claims it for a short time. If the outcome of an earlier attempt is
    unknown, Clerk is asked first whether it already has this invitation, so nobody gets two
    emails. The steps before and after the calls to Clerk are separate transactions. The result
    is only saved while the claim still holds, so it never overwrites a revoke.

    It needs no permission because only the system calls it. ``InviteUsers`` checks
    ``user:manage``.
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

    def execute(self, invitation_id: UUID, *, reopen: bool = True) -> None:
        """``reopen`` also sends one that has failed or expired, as the operator command does."""
        reference = self._directory.find_invitation(invitation_id)
        if reference is None:
            raise NotFoundError()
        actor = invitation_worker(reference.organization_id, source=self._source)
        claim = uuid4().hex
        with self._open_unit_of_work(actor) as uow:
            now = datetime.now(UTC)
            invitation = uow.invitations.lock(invitation_id)
            state = invitation_state(invitation.status, invitation.expires_at, now=now)
            can_reopen = reopen and state in (InvitationState.FAILED, InvitationState.EXPIRED)
            if state is not InvitationState.PENDING_SEND and not can_reopen:
                raise InvitationNotOpenError(details={"current_status": state})
            if not invitation.is_wanted:
                uow.invitations.mark_revoked(invitation_id)
                uow.audit.record(
                    action="invitation.revoked",
                    resource_type=INVITATION,
                    resource_id=invitation_id,
                    reason="switched_off",
                )
                uow.commit()
                raise InvitationNotOpenError(details={"current_status": InvitationStatus.REVOKED})
            if invitation.claimed_until is not None and invitation.claimed_until > now:
                raise OperationInProgressError()
            if can_reopen:
                uow.invitations.mark_pending(invitation_id)
                invitation = uow.invitations.lock(invitation_id)
            uow.invitations.start_sending(invitation_id, claim=claim, until=now + CLAIM_TIME)
            uow.commit()

        try:
            clerk_invitation_id = self._deliver(invitation)
        except IdentityProviderRejectedError as error:
            error_class = str(error.details.get("error_class", "rejected"))
            with self._open_unit_of_work(actor) as uow:
                if uow.invitations.lock(invitation_id).claimed_by == claim:
                    uow.invitations.mark_failed(invitation_id, error_class=error_class)
                    uow.audit.record(
                        action="invitation.sent",
                        resource_type=INVITATION,
                        resource_id=invitation_id,
                        outcome=AuditOutcome.FAILED,
                        reason=error_class,
                    )
                    uow.commit()
            raise
        except ServiceUnavailableError:
            with self._open_unit_of_work(actor) as uow:
                if uow.invitations.lock(invitation_id).claimed_by == claim:
                    uow.invitations.stop_sending(invitation_id)
                    uow.commit()
            raise

        now = datetime.now(UTC)
        with self._open_unit_of_work(actor) as uow:
            current = uow.invitations.lock(invitation_id)
            if current.claimed_by != claim:
                if current.status is InvitationStatus.REVOKED:
                    # It was revoked while Clerk was creating it, so Clerk must hear it again.
                    ask_worker(uow, REVOKE_EVENT, invitation_id)
                    uow.commit()
                raise InvitationNotOpenError(details={"current_status": current.status})
            uow.invitations.mark_sent(
                invitation_id,
                clerk_invitation_id=clerk_invitation_id,
                sent_at=now,
                expires_at=now + timedelta(days=self._expiry_days),
            )
            uow.audit.record(
                action="invitation.sent", resource_type=INVITATION, resource_id=invitation_id
            )
            uow.commit()

    def _deliver(self, invitation: InvitationRecord) -> str | None:
        if invitation.user_is_linked:
            return None  # They already sign in, and accept it at their next ``GET /me``.
        found: str | None = None
        for existing in self._provider.open_invitations(
            email=invitation.email, reference=invitation.id
        ):
            if existing.send_number == invitation.resend_count:
                found = existing.id  # From an attempt whose answer was lost.
            else:
                # From before it was sent again. Two working links would confuse everybody.
                self._provider.revoke_invitation(existing.id)
        return found or self._provider.create_invitation(
            email=invitation.email,
            reference=invitation.id,
            send_number=invitation.resend_count,
            redirect_url=self._redirect_url,
            expires_in_days=self._expiry_days,
        )
