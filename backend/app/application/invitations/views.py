"""Who can sign in, and who still needs an invitation (Doc 09 §26.5). Read only."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.paging import Page
from app.domain.organizations.enums import InvitationAction, InvitationProblem, Role
from app.domain.setup.enums import InvitationState


@dataclass(frozen=True, slots=True, kw_only=True)
class InvitationFilter:
    states: Collection[InvitationState] = ()
    role: Role | None = None
    customer_id: UUID | None = None
    # None: everybody.
    user_ids: Collection[UUID] | None = None
    # Somebody who is switched off needs no invitation, so normally they are left out. They are
    # shown while an invitation that was sent can still be taken back.
    include_switched_off: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class PersonAccess:
    """One person in one place: as admin, as technician, or as contact of one customer.

    A contact of two customers is here twice, with an invitation for each.
    """

    # The membership. Only for the place in the list.
    id: UUID
    user_id: UUID
    name: str
    email: str
    role: Role
    technician_id: UUID | None
    customer_account_id: UUID | None
    customer_name: str | None
    # Not switched off.
    is_wanted: bool
    status: InvitationState
    # The latest one. It says nothing about somebody who can sign in without one.
    invitation_id: UUID | None
    sent_at: datetime | None
    expires_at: datetime | None
    error_class: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class InvitationView:
    """What a screen shows about it, and what this admin can do."""

    access: PersonAccess
    problem: InvitationProblem | None
    allowed_actions: Sequence[InvitationAction]


class InvitationViews(Protocol):
    def list(
        self, page: Page, wanted: InvitationFilter, *, now: datetime
    ) -> Sequence[PersonAccess]:
        """Ordered by name."""
        ...

    def waiting_people(self, *, now: datetime) -> Mapping[InvitationState, int]:
        """How many have not signed in yet, without those who are switched off."""
        ...
