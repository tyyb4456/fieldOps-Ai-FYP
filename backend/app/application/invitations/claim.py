"""Links a Clerk account to the person an admin invited (Doc 04 §5)."""

import logging
from datetime import UTC, datetime

from app.application.context import ActorContext
from app.application.identity.ports import IdentityDirectory, IdentityProvider, InvitationRef
from app.application.ports import UnitOfWorkFactory
from app.common.types import ActionSource, ActorType
from app.domain.organizations.rules import claim_refusal

logger = logging.getLogger(__name__)


class ClaimInvitations:
    """Accepts every open invitation for the verified email of a Clerk account.

    There can be several, because two organizations may invite the same person. They all
    point to the same user. Each is accepted in its own transaction, inside its own
    organization, and running this twice changes nothing.

    It needs no permission: the caller has none yet. The verified email and the invitation
    are the proof.
    """

    def __init__(
        self,
        directory: IdentityDirectory,
        provider: IdentityProvider,
        open_unit_of_work: UnitOfWorkFactory,
    ) -> None:
        self._directory = directory
        self._provider = provider
        self._open_unit_of_work = open_unit_of_work

    def execute(self, clerk_user_id: str, *, request_id: str | None) -> None:
        # Clerk is asked first, while no transaction is open.
        email = self._provider.verified_primary_email(clerk_user_id)
        if email is None:
            logger.info("no verified email")
            return
        for invitation in self._directory.claimable_invitations(email):
            self._claim(invitation, clerk_user_id, email, request_id)

    def _claim(
        self, invitation: InvitationRef, clerk_user_id: str, email: str, request_id: str | None
    ) -> None:
        actor = ActorContext(
            actor_type=ActorType.USER,
            user_id=invitation.user_id,
            clerk_user_id=clerk_user_id,
            organization_id=invitation.organization_id,
            source=ActionSource.API,
            request_id=request_id,
        )
        with self._open_unit_of_work(actor) as uow:
            now = datetime.now(UTC)
            # Everything is read again under a lock: another request may have been faster.
            state = uow.invitations.lock_for_claim(invitation.id)
            refusal = claim_refusal(
                state, clerk_user_id=clerk_user_id, verified_email=email, now=now
            )
            if refusal is not None:
                logger.info(
                    "invitation not claimed",
                    extra={"invitation_id": str(invitation.id), "refusal": refusal},
                )
                return
            uow.invitations.accept(invitation.id, clerk_user_id=clerk_user_id, now=now)
            uow.audit.record(
                action="invitation.accepted",
                resource_type="user_invitation",
                resource_id=invitation.id,
                changes={"user_id": state.user_id, "account_linked": state.clerk_user_id is None},
            )
            uow.commit()
