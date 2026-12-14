"""What an admin does with invitations (Doc 09 §26.5). A worker sends them afterwards."""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.invitations.describe import describe
from app.application.invitations.events import (
    INVITATION,
    INVITATION_REQUESTED,
    REVOKE_EVENT,
    SEND_EVENT,
    ask_worker,
)
from app.application.invitations.views import InvitationFilter, InvitationView, PersonAccess
from app.application.organizations.ports import InvitationTarget
from app.application.paging import Page
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.setup.read import SetupReader, clean_page
from app.common.exceptions import (
    InvalidInputError,
    InvitationNotOpenError,
    NotFoundError,
    RateLimitedError,
)
from app.domain.organizations.enums import InvitationAction, InviteOutcome
from app.domain.organizations.invitations import invitation_actions, invitation_state
from app.domain.organizations.rules import INVITATIONS_PER_HOUR
from app.domain.setup.enums import InvitationState

MAX_INVITED_TOGETHER = 200
_HOUR = timedelta(hours=1)
# More places than one person has.
_ALL = 10_000


class ListInvitations(SetupReader):
    def execute(
        self, actor: ActorContext, page: Page, wanted: InvitationFilter
    ) -> Sequence[InvitationView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            found = uow.invitation_views.list(clean_page(page), wanted, now=datetime.now(UTC))
        return [describe(actor, access) for access in found]


class _ManagesInvitations:
    required_permission: ClassVar[Permission] = Permission.USER_MANAGE

    def __init__(
        self, open_unit_of_work: UnitOfWorkFactory, *, per_hour: int = INVITATIONS_PER_HOUR
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._per_hour = per_hour

    def _check_limit(self, uow: UnitOfWork, wanted: int) -> None:
        """Call this before anything else is locked."""
        used = uow.invitations.requested_since(datetime.now(UTC) - _HOUR)
        if used + wanted > self._per_hour:
            raise RateLimitedError(
                "Too many invitations in one hour. Try again later.",
                details={"remaining": max(self._per_hour - used, 0)},
            )


def _request(uow: UnitOfWork, invitation_id: UUID) -> None:
    uow.audit.record(
        action=INVITATION_REQUESTED, resource_type=INVITATION, resource_id=invitation_id
    )
    ask_worker(uow, SEND_EVENT, invitation_id)


def _outcome(places: Sequence[PersonAccess]) -> InviteOutcome:
    """Of somebody who needs no new invitation anywhere."""
    states = {place.status for place in places if place.is_wanted}
    if not states.isdisjoint((InvitationState.PENDING_SEND, InvitationState.SENT)):
        return InviteOutcome.ALREADY_PENDING
    if InvitationState.ACCEPTED in states:
        return InviteOutcome.ALREADY_ACTIVE
    return InviteOutcome.SWITCHED_OFF


class InviteUsers(_ManagesInvitations):
    """Invites people who were already added, also those whose invitation failed or expired.

    Somebody who is a contact of two customers gets an invitation for each. All or nothing: an
    unknown person or too many invitations stop the whole request.
    """

    def execute(
        self, actor: ActorContext, user_ids: Sequence[UUID], *, idempotency_key: str
    ) -> Mapping[UUID, InviteOutcome]:
        actor.require(self.required_permission)
        people = list(dict.fromkeys(user_ids))
        if not 1 <= len(people) <= MAX_INVITED_TOGETHER:
            raise InvalidInputError(
                f"Choose between 1 and {MAX_INVITED_TOGETHER} people.",
                details={"field": "user_ids"},
            )
        operation = "invitation.invite"
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=operation,
                key=idempotency_key,
                request={"user_ids": sorted(str(user_id) for user_id in people)},
            )
            if earlier is not None:
                return {
                    UUID(user_id): InviteOutcome(str(outcome))
                    for user_id, outcome in earlier.result.items()
                }
            # Also makes two admins wait for each other, so nobody is invited twice.
            self._check_limit(uow, 0)
            outcomes = self._invite(uow, actor, people)
            uow.idempotency.complete(
                operation=operation,
                key=idempotency_key,
                resource_id=None,
                result={str(user_id): outcome for user_id, outcome in outcomes.items()},
            )
            uow.commit()
            return outcomes

    def _invite(
        self, uow: UnitOfWork, actor: ActorContext, people: Collection[UUID]
    ) -> dict[UUID, InviteOutcome]:
        places: dict[UUID, list[PersonAccess]] = defaultdict(list)
        everything = InvitationFilter(user_ids=people, include_switched_off=True)
        for place in uow.invitation_views.list(Page(limit=_ALL), everything, now=datetime.now(UTC)):
            places[place.user_id].append(place)
        if len(places) != len(people):
            raise NotFoundError()
        to_invite = {
            user_id: [
                place
                for place in places[user_id]
                if InvitationAction.INVITE
                in invitation_actions(place.status, is_wanted=place.is_wanted)
            ]
            for user_id in people
        }
        self._check_limit(uow, sum(len(found) for found in to_invite.values()))
        for found in to_invite.values():
            for place in found:
                _invite_to(uow, actor, place)
        return {
            user_id: InviteOutcome.QUEUED if to_invite[user_id] else _outcome(places[user_id])
            for user_id in people
        }


def _invite_to(uow: UnitOfWork, actor: ActorContext, place: PersonAccess) -> None:
    again = (InvitationState.EXPIRED, InvitationState.FAILED)
    if place.status in again and place.invitation_id is not None:
        invitation_id = place.invitation_id
        uow.invitations.lock(invitation_id)
        uow.invitations.mark_pending(invitation_id)
    else:
        invitation_id = uow.invitations.add(
            InvitationTarget(
                user_id=place.user_id,
                email=place.email,
                role=place.role,
                technician_id=place.technician_id,
                customer_account_id=place.customer_account_id,
            ),
            invited_by=actor.user_id,
        )
    _request(uow, invitation_id)


class _ChangesOneInvitation(_ManagesInvitations):
    action: ClassVar[InvitationAction]

    def _run(
        self, actor: ActorContext, invitation_id: UUID, idempotency_key: str, *, costs: int
    ) -> None:
        operation = f"invitation.{self.action}"
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=operation,
                key=idempotency_key,
                request={"invitation_id": str(invitation_id)},
            )
            if earlier is not None:
                return
            if costs:
                self._check_limit(uow, costs)
            invitation = uow.invitations.lock(invitation_id)
            state = invitation_state(
                invitation.status, invitation.expires_at, now=datetime.now(UTC)
            )
            if self.action not in invitation_actions(state, is_wanted=invitation.is_wanted):
                raise InvitationNotOpenError(details={"current_status": state})
            self._change(uow, invitation_id)
            uow.idempotency.complete(
                operation=operation, key=idempotency_key, resource_id=invitation_id, result={}
            )
            uow.commit()

    def _change(self, uow: UnitOfWork, invitation_id: UUID) -> None:
        raise NotImplementedError


class ResendInvitation(_ChangesOneInvitation):
    """Sends it once more. The worker makes the old link stop working first."""

    action = InvitationAction.RESEND

    def execute(self, actor: ActorContext, invitation_id: UUID, *, idempotency_key: str) -> None:
        actor.require(self.required_permission)
        self._run(actor, invitation_id, idempotency_key, costs=1)

    def _change(self, uow: UnitOfWork, invitation_id: UUID) -> None:
        uow.invitations.mark_pending(invitation_id)
        _request(uow, invitation_id)


class RevokeInvitation(_ChangesOneInvitation):
    """Takes effect at once: ``ClaimInvitations`` refuses it. Clerk hears about it afterwards."""

    action = InvitationAction.REVOKE

    def execute(self, actor: ActorContext, invitation_id: UUID, *, idempotency_key: str) -> None:
        actor.require(self.required_permission)
        self._run(actor, invitation_id, idempotency_key, costs=0)

    def _change(self, uow: UnitOfWork, invitation_id: UUID) -> None:
        uow.invitations.mark_revoked(invitation_id)
        uow.audit.record(
            action="invitation.revoked", resource_type=INVITATION, resource_id=invitation_id
        )
        ask_worker(uow, REVOKE_EVENT, invitation_id)
