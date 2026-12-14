"""What workers do with invitations (Doc 08 §14.2).

Nobody is signed in here, and no admin waits for an answer. A task can be delivered twice, so
the receipt of its event is saved together with what comes of it.
"""

import logging
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.application.identity.ports import IdentityDirectory, IdentityProvider, InvitationRef
from app.application.invitations.events import (
    INVITATION,
    REVOKE_EVENT,
    SEND_EVENT,
    ask_worker,
    invitation_worker,
)
from app.application.invitations.send import CLAIM_TIME, SendInvitation
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import (
    IdentityProviderRejectedError,
    InvitationNotOpenError,
    NotFoundError,
    OperationInProgressError,
    PostponedError,
    ServiceUnavailableError,
)
from app.common.types import AuditOutcome
from app.domain.organizations.enums import InvitationStatus
from app.domain.organizations.invitations import SERVICE_UNAVAILABLE

logger = logging.getLogger(__name__)

# With these waits, about an hour after the first attempt.
MAX_ATTEMPTS = 8
FIRST_RETRY = timedelta(seconds=30)
LONGEST_RETRY = timedelta(minutes=30)
# Longer than any attempt and its retries in the queue should take.
FORGOTTEN_AFTER = timedelta(minutes=15)
BATCH = 200


def _wait(attempt: int) -> timedelta:
    doubled = FIRST_RETRY
    for _ in range(1, attempt):
        doubled = min(doubled * 2, LONGEST_RETRY)
    return doubled


def _spread(wait: timedelta) -> timedelta:
    """Hundreds of invitations can wait for the same moment."""
    return wait + timedelta(seconds=random.uniform(0, 20))  # noqa: S311 - not a secret


class _AnswersEvent:
    """Does the work of one event, and plans the next attempt if the provider has no answer.

    The next attempt is a new event with a later time. It survives a restart of the queue.
    """

    consumer: str
    event_type: str

    def __init__(
        self,
        directory: IdentityDirectory,
        open_unit_of_work: UnitOfWorkFactory,
    ) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def _answer(
        self,
        event_id: UUID,
        organization_id: UUID,
        invitation_id: UUID,
        attempt: int,
        work: Callable[[], None],
    ) -> None:
        reference = self._directory.find_invitation(invitation_id)
        if reference is None or reference.organization_id != organization_id:
            raise NotFoundError()
        actor = invitation_worker(organization_id)
        with self._open_unit_of_work(actor) as uow:
            if uow.receipts.has(event_id, self.consumer):
                return
        again: tuple[int, timedelta] | None = None
        gave_up = False
        try:
            work()
        except (InvitationNotOpenError, IdentityProviderRejectedError) as error:
            # Revoked or sent meanwhile, or it failed for good and the admin can see that.
            logger.info(
                "invitation was not sent",
                extra={"invitation_id": str(invitation_id), "error": error.code},
            )
        except OperationInProgressError:
            # Another worker is sending it. If that one dies, somebody must look again.
            again = attempt, CLAIM_TIME
        except PostponedError as error:
            again = attempt, _spread(error.wait)
        except ServiceUnavailableError:
            gave_up = attempt >= MAX_ATTEMPTS
            again = None if gave_up else (attempt + 1, _spread(_wait(attempt)))
        with self._open_unit_of_work(actor) as uow:
            if not uow.receipts.add(event_id, self.consumer):
                return
            if again is not None:
                next_attempt, delay = again
                ask_worker(uow, self.event_type, invitation_id, attempt=next_attempt, delay=delay)
            if gave_up:
                self._give_up(uow, invitation_id)
            uow.commit()

    def _give_up(self, uow: UnitOfWork, invitation_id: UUID) -> None:
        logger.error(
            "invitation worker gave up",
            extra={"invitation_id": str(invitation_id), "consumer": self.consumer},
        )


class SendRequestedInvitation(_AnswersEvent):
    """It needs no permission because only a worker calls it, for an event that a use case with
    a permission check has saved."""

    consumer = "send_invitation"
    event_type = SEND_EVENT

    def __init__(
        self,
        directory: IdentityDirectory,
        open_unit_of_work: UnitOfWorkFactory,
        send: SendInvitation,
    ) -> None:
        super().__init__(directory, open_unit_of_work)
        self._send = send

    def execute(
        self, event_id: UUID, organization_id: UUID, invitation_id: UUID, *, attempt: int
    ) -> None:
        self._answer(
            event_id,
            organization_id,
            invitation_id,
            attempt,
            lambda: self._send.execute(invitation_id, reopen=False),
        )

    def _give_up(self, uow: UnitOfWork, invitation_id: UUID) -> None:
        super()._give_up(uow, invitation_id)
        invitation = uow.invitations.lock(invitation_id)
        if invitation.status is InvitationStatus.PENDING_SEND and invitation.claimed_by is None:
            uow.invitations.mark_failed(invitation_id, error_class=SERVICE_UNAVAILABLE)
            uow.audit.record(
                action="invitation.sent",
                resource_type=INVITATION,
                resource_id=invitation_id,
                outcome=AuditOutcome.FAILED,
                reason=SERVICE_UNAVAILABLE,
            )


class RevokeAtProvider(_AnswersEvent):
    """Best effort. Without it the link still opens, but our own check refuses the person.

    It needs no permission because only a worker calls it, after ``RevokeInvitation``.
    """

    consumer = "revoke_clerk_invitation"
    event_type = REVOKE_EVENT

    def __init__(
        self,
        directory: IdentityDirectory,
        open_unit_of_work: UnitOfWorkFactory,
        provider: IdentityProvider,
    ) -> None:
        super().__init__(directory, open_unit_of_work)
        self._provider = provider

    def execute(
        self, event_id: UUID, organization_id: UUID, invitation_id: UUID, *, attempt: int
    ) -> None:
        def revoke() -> None:
            with self._open_unit_of_work(invitation_worker(organization_id)) as uow:
                invitation = uow.invitations.lock(invitation_id)
            if invitation.status is not InvitationStatus.REVOKED:
                return
            for existing in self._provider.open_invitations(
                email=invitation.email, reference=invitation_id
            ):
                self._provider.revoke_invitation(existing.id)

        self._answer(event_id, organization_id, invitation_id, attempt, revoke)


class _LooksAtInvitations:
    def __init__(self, directory: IdentityDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def _each(
        self,
        find: Callable[[], list[InvitationRef]],
        change: Callable[[UnitOfWork, UUID], bool],
    ) -> int:
        """Each in its own transaction. Ends when nothing new is found."""
        seen: set[UUID] = set()
        changed = 0
        while found := [row for row in find() if row.id not in seen]:
            for reference in found:
                seen.add(reference.id)
                with self._open_unit_of_work(invitation_worker(reference.organization_id)) as uow:
                    if change(uow, reference.id):
                        uow.commit()
                        changed += 1
        return changed


class ExpireInvitations(_LooksAtInvitations):
    """Marks invitations that were not used in time. The screens show them as expired before.

    It needs no permission because only the scheduler calls it.
    """

    def execute(self, *, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)

        def expire(uow: UnitOfWork, invitation_id: UUID) -> bool:
            invitation = uow.invitations.lock(invitation_id)
            # Accepted, revoked, or sent again since it was found.
            if (
                invitation.status is not InvitationStatus.SENT
                or invitation.expires_at is None
                or invitation.expires_at > now
            ):
                return False
            uow.invitations.mark_expired(invitation_id)
            uow.audit.record(
                action="invitation.expired", resource_type=INVITATION, resource_id=invitation_id
            )
            return True

        return self._each(
            lambda: list(self._directory.overdue_invitations(now=now, limit=BATCH)), expire
        )


class ResumeInvitations(_LooksAtInvitations):
    """Asks again for invitations that wait to be sent, but that no event will send.

    For example when the queue lost its messages. It needs no permission because only the
    scheduler calls it.
    """

    def execute(self, *, now: datetime | None = None) -> int:
        before = (now or datetime.now(UTC)) - FORGOTTEN_AFTER

        def resume(uow: UnitOfWork, invitation_id: UUID) -> bool:
            if uow.invitations.lock(invitation_id).status is not InvitationStatus.PENDING_SEND:
                return False
            ask_worker(uow, SEND_EVENT, invitation_id)
            return True

        return self._each(
            lambda: list(self._directory.forgotten_invitations(before=before, limit=BATCH)), resume
        )
