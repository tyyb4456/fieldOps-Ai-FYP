"""Inviting people: the screens, the workers, and everything that can go wrong between us and
Clerk."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.invitations.events import INVITATION, REVOKE_EVENT, SEND_EVENT
from app.application.invitations.send import CLAIM_TIME
from app.application.waiting import MAX_ATTEMPTS
from app.common.exceptions import IdentityProviderRejectedError, NotFoundError
from app.common.types import OutboxStatus
from app.config import Settings
from app.domain.organizations.enums import (
    CustomerAccountStatus,
    InvitationStatus,
    MembershipStatus,
    Role,
    UserStatus,
)
from app.domain.technicians.enums import TechnicianStatus
from app.infrastructure.database.models import (
    AuditEvent,
    CustomerAccount,
    EventReceipt,
    OutboxEvent,
    TechnicianProfile,
    User,
    UserInvitation,
)
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.workers.jobs import (
    Envelope,
    Services,
    direct_handlers,
    expire_invitations,
    resume_invitations,
    send_invitation,
)
from tests.integration.signin import FakeClerk, Invited, call, invite
from tests.integration.test_intake import Http, http, key
from tests.integration.world import World

__all__ = ["http"]

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
ADMIN = Role.ADMIN
PATH = "/admin/invitations"


@dataclass
class Invitations:
    http: Http
    clerk: FakeClerk
    session_factory: Factory
    services: Services

    @property
    def world(self) -> World:
        return self.http.world

    def technician(self, name: str = "Omar Rauf") -> UUID:
        """Added by an admin, not invited. Returns the user ID."""
        unique = uuid4().hex[:10]
        body = {"employee_ref": unique, "name": name, "email": f"{unique}@example.test"}
        saved = self.http(ADMIN, "/admin/technicians", body).json()
        return UUID(self.http(ADMIN, f"/admin/technicians/{saved['id']}").json()["user_id"])

    def contact(self, customer_id: UUID | str | None = None, email: str | None = None) -> UUID:
        customer_id = customer_id or self.world.ids[CustomerAccount]
        body = {"name": "Lena Voss", "email": email or f"{uuid4().hex[:10]}@example.test"}
        saved = self.http(ADMIN, f"/admin/customers/{customer_id}/contacts", body)
        return UUID(saved.json()["id"])

    def invite(self, *people: UUID, **options: Any) -> Any:
        return self.http(ADMIN, PATH, {"user_ids": [str(one) for one in people]}, **options)

    def outcomes(self, *people: UUID) -> list[str]:
        return [result["outcome"] for result in self.invite(*people).json()["results"]]

    def act(self, action: str, invitation_id: UUID, role: Role = ADMIN, **options: Any) -> Any:
        return self.http(role, f"{PATH}/{invitation_id}/{action}", {}, **options)

    def sent(self, person: UUID | None = None) -> UUID:
        """Somebody whose invitation was sent. Returns the user ID."""
        person = person or self.technician()
        assert self.outcomes(person) == ["queued"]
        self.work()
        assert self.row(person).status is InvitationStatus.SENT
        return person

    def row(self, person: UUID) -> UserInvitation:
        with self.session_factory() as session:
            return session.scalars(
                select(UserInvitation)
                .where(
                    UserInvitation.organization_id == self.world.organization_id,
                    UserInvitation.user_id == person,
                )
                .order_by(UserInvitation.created_at.desc())
                .limit(1)
            ).one()

    def listed(self, query: str = "") -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = self.http(ADMIN, f"{PATH}?{query}").json()["items"]
        return found

    def shown(self, person: UUID) -> dict[str, Any]:
        (item,) = [one for one in self.listed("limit=100") if one["user_id"] == str(person)]
        return item

    def work(self) -> None:
        """Everything that is due now, as the dispatcher and the workers do it."""
        OutboxDispatcher(
            self.session_factory, direct_handlers(self.services), self.world.organization_id
        ).run_once()

    def later(self, time: timedelta = timedelta(hours=2)) -> None:
        with self.session_factory.begin() as session:
            session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.organization_id == self.world.organization_id)
                .values(available_at=OutboxEvent.available_at - time)
            )

    def change(self, person: UUID, **values: Any) -> None:
        invitation_id = self.row(person).id
        with self.session_factory.begin() as session:
            session.execute(
                update(UserInvitation).where(UserInvitation.id == invitation_id).values(**values)
            )

    def events(self, event_type: str) -> list[OutboxEvent]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(OutboxEvent)
                    .where(
                        OutboxEvent.organization_id == self.world.organization_id,
                        OutboxEvent.event_type == event_type,
                    )
                    .order_by(OutboxEvent.created_at)
                )
            )

    def audit(self, person: UUID) -> list[str]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(AuditEvent.action)
                    .where(AuditEvent.resource_id == self.row(person).id)
                    .order_by(AuditEvent.created_at)
                )
            )


@pytest.fixture
def invitations(
    http: Http, clerk: FakeClerk, session_factory: Factory, db_settings: Settings
) -> Invitations:
    services = Services.build(db_settings, session_factory=session_factory, provider=clerk)
    return Invitations(http, clerk, session_factory, services)


def _error(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


# --- Inviting -----------------------------------------------------------------------------


def test_an_invited_technician_can_sign_in(
    invitations: Invitations, signed_in_app: FastAPI, clerk: FakeClerk
) -> None:
    person = invitations.technician()
    assert invitations.shown(person)["status"] == "not_invited"
    assert invitations.shown(person)["allowed_actions"] == ["invite"]

    answer = invitations.invite(person)

    assert answer.status_code == 202
    assert answer.json() == {"results": [{"user_id": str(person), "outcome": "queued"}]}
    waiting = invitations.shown(person)
    assert (waiting["status"], waiting["allowed_actions"]) == ("pending_send", ["revoke"])
    assert not clerk.sent  # Nobody waits for Clerk while the admin waits for us.

    invitations.work()

    row = invitations.row(person)
    assert clerk.sent == [
        {
            "email": row.email,
            "redirect_url": "http://localhost:5173/accept-invitation",
            "expires_in_days": 14,
        }
    ]
    assert (row.invited_by_user_id, row.claimed_by) == (invitations.world.admin_id, None)
    shown = invitations.shown(person)
    assert (shown["status"], shown["allowed_actions"]) == ("sent", ["resend", "revoke"])
    assert shown["sent_at"] and shown["expires_at"]

    clerk_user_id = f"user_{uuid4().hex}"
    clerk.emails[clerk_user_id] = row.email
    assert call(signed_in_app, clerk_user_id).json()["roles"] == ["technician"]
    assert invitations.shown(person)["status"] == "accepted"
    assert invitations.shown(person)["allowed_actions"] == []
    assert invitations.audit(person) == [
        "invitation.requested",
        "invitation.sent",
        "invitation.accepted",
    ]


def test_several_people_at_once_get_one_answer_each(invitations: Invitations) -> None:
    new, pending = invitations.technician(), invitations.contact()
    invitations.invite(pending)
    off = invitations.technician()
    with invitations.session_factory.begin() as session:
        session.execute(
            update(TechnicianProfile)
            .where(TechnicianProfile.user_id == off)
            .values(status=TechnicianStatus.INACTIVE)
        )
    active = invitations.world.technician_user_id

    assert invitations.outcomes(new, new, pending, active, off) == [
        "queued",
        "already_pending",
        "already_active",
        "switched_off",
    ]
    assert len(invitations.events(SEND_EVENT)) == 2


def test_a_contact_of_two_customers_is_invited_to_both(
    invitations: Invitations, signed_in_app: FastAPI, clerk: FakeClerk
) -> None:
    second = invitations.http(ADMIN, "/admin/customers", {"account_ref": "C-2", "name": "Beta"})
    email = f"{uuid4().hex}@example.test"
    person = invitations.contact(email=email)
    assert invitations.contact(second.json()["id"], email) == person

    assert invitations.outcomes(person) == ["queued"]
    invitations.work()

    assert len(clerk.sent) == 2
    clerk_user_id = f"user_{uuid4().hex}"
    clerk.emails[clerk_user_id] = email
    assert call(signed_in_app, clerk_user_id).json()["roles"] == ["customer"]
    states = {
        item["customer_name"]: item["status"]
        for item in invitations.listed("role=customer")
        if item["user_id"] == str(person)
    }
    assert states == {"Acme": "accepted", "Beta": "accepted"}


def test_who_may_invite_and_whom(invitations: Invitations, org_b: World) -> None:
    person = invitations.sent()
    invitation = invitations.row(person).id
    for role in (Role.TECHNICIAN, Role.CUSTOMER):
        body = {"user_ids": [str(person)]}
        assert _error(invitations.http(role, PATH, body)) == (403, "PERMISSION_DENIED")
        assert _error(invitations.http(role, PATH)) == (403, "PERMISSION_DENIED")
        for action in ("resend", "revoke"):
            refused = invitations.act(action, invitation, role)
            assert _error(refused) == (403, "PERMISSION_DENIED")

    # Somebody else's person stops the whole request, also when the others are fine.
    new = invitations.technician()
    for stranger in (org_b.technician_user_id, uuid4()):
        assert _error(invitations.invite(new, stranger)) == (404, "NOT_FOUND")
    assert invitations.shown(new)["status"] == "not_invited"
    for action in ("resend", "revoke"):
        for foreign in (org_b.ids[UserInvitation], uuid4()):
            assert _error(invitations.act(action, foreign)) == (404, "NOT_FOUND")


def test_what_inviting_refuses(invitations: Invitations) -> None:
    person = str(invitations.technician())
    bad: list[dict[str, Any]] = [
        {},
        {"user_ids": []},
        {"user_ids": ["x"]},
        {"user_ids": [str(uuid4()) for _ in range(201)]},
    ]
    for body in bad:
        code, name = _error(invitations.http(ADMIN, PATH, body))
        assert (code, name) == (422, "VALIDATION_FAILED"), body
    # The organization is never taken from a request.
    unknown = {"user_ids": [person], "organization_id": str(uuid4())}
    assert _error(invitations.http(ADMIN, PATH, unknown)) == (400, "INVALID_REQUEST")
    assert invitations.shown(UUID(person))["status"] == "not_invited"


def test_every_post_needs_a_key_and_is_done_once(invitations: Invitations) -> None:
    person, other = invitations.technician(), invitations.technician()
    assert invitations.invite(person, headers={}).status_code == 422

    same = key()
    first = invitations.invite(person, key=same)
    assert invitations.invite(person, key=same).json() == first.json()
    assert _error(invitations.invite(other, key=same)) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert len(invitations.events(SEND_EVENT)) == 1
    invitations.work()

    invitation, strange = invitations.row(person).id, invitations.row(invitations.sent(other)).id
    for action, event in (("resend", SEND_EVENT), ("revoke", REVOKE_EVENT)):
        assert invitations.act(action, invitation, headers={}).status_code == 422
        before, same = len(invitations.events(event)), key()
        for _ in range(2):
            assert invitations.act(action, invitation, key=same).is_success
        assert len(invitations.events(event)) == before + 1
        reused = invitations.act(action, strange, key=same)
        assert _error(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
        invitations.work()


def test_the_limit_per_hour(invitations: Invitations, signed_in_app: FastAPI) -> None:
    signed_in_app.state.settings = signed_in_app.state.settings.model_copy(
        update={"invitations_per_hour": 3}
    )
    people = [invitations.technician() for _ in range(3)]
    invitations.sent(people[0])
    assert invitations.act("resend", invitations.row(people[0]).id).status_code == 202

    refused = invitations.invite(*people[1:])

    assert _error(refused) == (429, "RATE_LIMITED")
    assert refused.json()["error"]["details"]["remaining"] == 1
    assert invitations.shown(people[1])["status"] == "not_invited"
    assert invitations.outcomes(people[1]) == ["queued"]
    invitations.work()
    assert _error(invitations.act("resend", invitations.row(people[0]).id))[0] == 429
    # Somebody who needs no email costs nothing, and neither does a revoke.
    assert invitations.outcomes(people[1]) == ["already_pending"]
    assert invitations.act("revoke", invitations.row(people[0]).id).status_code == 200
    with invitations.session_factory.begin() as session:
        # The limit counts audit entries, and the database lets nobody change those.
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.execute(
            update(AuditEvent)
            .where(AuditEvent.organization_id == invitations.world.organization_id)
            .values(created_at=AuditEvent.created_at - timedelta(hours=1))
        )
    assert invitations.outcomes(people[2]) == ["queued"]


def test_two_admins_who_invite_the_same_person_send_one_email(invitations: Invitations) -> None:
    person = invitations.technician()
    start = threading.Barrier(2)

    def one(_: int) -> str:
        start.wait()
        return invitations.outcomes(person)[0]

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(one, range(2))) == ["already_pending", "queued"]
    invitations.work()
    assert len(invitations.clerk.sent) == 1


# --- The list -----------------------------------------------------------------------------


def test_the_list_shows_everybody_and_can_be_filtered(
    invitations: Invitations, session_factory: Factory
) -> None:
    world = invitations.world
    technician, contact = invitations.technician("Zoe New"), invitations.contact()
    invite(session_factory, world, ADMIN, status=InvitationStatus.FAILED)
    expired = invite(
        session_factory, world, Role.TECHNICIAN, expires_in=timedelta(seconds=-1)
    ).user_id

    def people(query: str) -> set[str]:
        return {item["user_id"] for item in invitations.listed(query)}

    assert len(people("")) == 7
    not_invited = {str(technician), str(contact)}
    assert people("status=not_invited") == not_invited
    assert people("status=expired") == {str(expired)}
    assert people("status=expired&status=not_invited") == not_invited | {str(expired)}
    assert people("role=customer") == {str(contact), str(world.customer_id)}
    assert people("q=zoe") == {str(technician)}
    assert people("q=acme") == {str(contact), str(world.customer_id)}
    assert people("q=%25") == set()
    assert invitations.http(ADMIN, f"{PATH}?status=gone").status_code == 422

    names: list[str] = []
    cursor: str | None = ""
    while cursor is not None:
        query = f"?limit=2&cursor={cursor}" if cursor else "?limit=2"
        page = invitations.http(ADMIN, PATH + query).json()
        names += [item["name"] for item in page["items"]]
        cursor = page["next_cursor"]
    assert len(names) == 7
    assert names == sorted(names, key=str.lower)


def test_the_setup_status_counts_exactly_the_people_in_the_list(
    invitations: Invitations, session_factory: Factory
) -> None:
    world = invitations.world
    invitations.technician()
    invitations.contact()
    waiting = invitations.technician()
    invitations.invite(waiting)
    for role in Role:
        invite(session_factory, world, role, status=InvitationStatus.FAILED)
        invite(session_factory, world, role, expires_in=timedelta(seconds=-1))
        # These are switched off, so they need nothing.
        off = MembershipStatus.INACTIVE
        invite(session_factory, world, role, status=InvitationStatus.FAILED, membership=off)

    issues = {
        issue["code"]: issue["count"]
        for issue in invitations.http(ADMIN, "/admin/setup/status").json()["issues"]
    }

    for code, count, query in (
        ("INVITES_NOT_SENT", 3, "status=not_invited&status=pending_send"),
        ("INVITATION_FAILED", 3, "status=failed"),
        ("INVITATION_EXPIRED", 3, "status=expired"),
    ):
        assert (issues[code], len(invitations.listed(query))) == (count, count), code


def test_the_pages_of_a_person_show_the_same(invitations: Invitations) -> None:
    world = invitations.world
    technician, contact = invitations.sent(), invitations.contact()
    profile = invitations.shown(technician)["technician_id"]

    details = invitations.http(ADMIN, f"/admin/technicians/{profile}").json()
    contacts = invitations.http(
        ADMIN, f"/admin/customers/{world.ids[CustomerAccount]}/contacts"
    ).json()["items"]

    assert details["invitation"] == invitations.shown(technician)
    by_person = {row["user_id"]: row["invitation"] for row in contacts}
    assert by_person[str(contact)] == invitations.shown(contact)
    assert by_person[str(world.customer_id)]["allowed_actions"] == []


# --- Resend and revoke --------------------------------------------------------------------


def test_resending_makes_the_old_link_useless(invitations: Invitations) -> None:
    person = invitations.sent()
    invitation = invitations.row(person)
    assert invitation.clerk_invitation_id == "inv_0"

    assert invitations.act("resend", invitation.id).status_code == 202
    invitations.work()

    again = invitations.row(person)
    assert again.id == invitation.id
    assert (again.clerk_invitation_id, again.resend_count) == ("inv_1", 1)
    assert invitations.clerk.revoked == ["inv_0"]
    assert len(invitations.clerk.sent) == 2


def test_a_revoked_invitation_lets_nobody_in_and_can_be_replaced(
    invitations: Invitations, signed_in_app: FastAPI
) -> None:
    person = invitations.sent()
    invitation = invitations.row(person)

    assert invitations.act("revoke", invitation.id).status_code == 200

    # At once, not only after Clerk knows.
    clerk_user_id = f"user_{uuid4().hex}"
    invitations.clerk.emails[clerk_user_id] = invitation.email
    assert call(signed_in_app, clerk_user_id).status_code == 403
    invitations.work()
    assert invitations.clerk.revoked == ["inv_0"]
    shown = invitations.shown(person)
    assert (shown["status"], shown["allowed_actions"]) == ("revoked", ["invite"])
    for action in ("resend", "revoke"):
        assert _error(invitations.act(action, invitation.id)) == (409, "INVITATION_NOT_OPEN")

    invitations.sent(person)
    assert invitations.row(person).id != invitation.id
    assert call(signed_in_app, clerk_user_id).status_code == 200


def test_what_can_be_done_depends_on_the_status(
    invitations: Invitations, session_factory: Factory
) -> None:
    def some(status: InvitationStatus, **options: Any) -> Invited:
        return invite(session_factory, invitations.world, status=status, **options)

    def refused(invited: Invited) -> set[str]:
        return {
            action
            for action in ("resend", "revoke")
            if invitations.act(action, invited.invitation_id).status_code == 409
        }

    assert refused(some(InvitationStatus.PENDING_SEND)) == {"resend"}
    assert refused(some(InvitationStatus.ACCEPTED)) == {"resend", "revoke"}
    switched_off = some(InvitationStatus.SENT, membership=MembershipStatus.INACTIVE)
    assert refused(switched_off) == {"resend"}
    for invited in (
        some(InvitationStatus.FAILED),
        some(InvitationStatus.EXPIRED),
        some(InvitationStatus.SENT, expires_in=timedelta(seconds=-1)),
    ):
        assert invitations.act("revoke", invited.invitation_id).status_code == 409
        assert invitations.act("resend", invited.invitation_id).status_code == 202


def test_failed_and_expired_ones_can_be_invited_again(
    invitations: Invitations, session_factory: Factory
) -> None:
    people = [
        invite(session_factory, invitations.world, status=InvitationStatus.FAILED).user_id,
        invite(session_factory, invitations.world, expires_in=timedelta(seconds=-1)).user_id,
    ]

    assert invitations.outcomes(*people) == ["queued", "queued"]
    invitations.work()

    assert {invitations.row(person).status for person in people} == {InvitationStatus.SENT}


# --- Between us and Clerk -----------------------------------------------------------------


def test_a_lost_answer_does_not_cause_a_second_email(invitations: Invitations) -> None:
    person = invitations.technician()
    invitations.invite(person)
    invitations.clerk.lose_next_answer = True

    for _ in range(2):  # The second time it is too early.
        invitations.work()
        assert invitations.row(person).status is InvitationStatus.PENDING_SEND
    invitations.later()
    invitations.work()

    assert invitations.row(person).clerk_invitation_id == "inv_0"
    assert len(invitations.clerk.sent) == 1


def test_a_lost_answer_of_a_resend_is_not_confused_with_the_old_invitation(
    invitations: Invitations,
) -> None:
    person = invitations.sent()
    invitations.act("resend", invitations.row(person).id)
    invitations.clerk.lose_next_answer = True
    invitations.work()
    invitations.later()
    invitations.work()

    assert invitations.row(person).clerk_invitation_id == "inv_1"
    assert invitations.clerk.revoked == ["inv_0"]
    assert len(invitations.clerk.sent) == 2


def test_when_clerk_is_away_for_long_the_admin_sees_it(invitations: Invitations) -> None:
    person = invitations.technician()
    invitations.invite(person)
    invitations.clerk.available = False

    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert invitations.row(person).status is InvitationStatus.PENDING_SEND
        assert invitations.events(SEND_EVENT)[-1].payload["attempt"] == attempt
        invitations.work()
        invitations.later()

    shown = invitations.shown(person)
    assert (shown["status"], shown["problem"]) == ("failed", "service_unavailable")
    invitations.work()
    assert len(invitations.events(SEND_EVENT)) == MAX_ATTEMPTS
    invitations.clerk.available = True
    assert invitations.act("resend", invitations.row(person).id).status_code == 202
    invitations.work()
    assert invitations.shown(person)["status"] == "sent"


def test_the_limit_of_clerk_only_makes_them_wait(invitations: Invitations) -> None:
    people = [invitations.technician() for _ in range(3)]
    invitations.clerk.allowed = 1
    invitations.invite(*people)

    def states() -> list[str]:
        return sorted(invitations.shown(person)["status"] for person in people)

    # More often than it would give up after real failures.
    for _ in range(MAX_ATTEMPTS + 2):
        invitations.work()
        assert states() == ["pending_send", "pending_send", "sent"]
        invitations.later()

    invitations.clerk.allowed = None
    invitations.work()
    assert states() == ["sent", "sent", "sent"]


def test_a_refused_address_is_shown_and_not_tried_again(invitations: Invitations) -> None:
    person = invitations.technician()
    invitations.clerk.create_error = IdentityProviderRejectedError(
        details={"error_class": "form_param_format_invalid"}
    )
    invitations.invite(person)
    invitations.work()

    shown = invitations.shown(person)
    assert (shown["status"], shown["problem"]) == ("failed", "address_refused")
    assert shown["allowed_actions"] == ["invite", "resend"]
    assert len(invitations.events(SEND_EVENT)) == 1


def _after_clerk_created_it(invitations: Invitations, action: Callable[[], object]) -> None:
    """Once, between the call to Clerk and saving its answer."""
    invitations.clerk.after_create = action


def test_a_revoke_is_never_overwritten(invitations: Invitations) -> None:
    """The admin revokes it in the moment in which Clerk creates it."""
    person = invitations.technician()
    invitations.invite(person)
    invitation_id = invitations.row(person).id

    def revoke() -> None:
        assert invitations.act("revoke", invitation_id).status_code == 200

    _after_clerk_created_it(invitations, revoke)
    invitations.work()

    assert invitations.row(person).status is InvitationStatus.REVOKED
    assert invitations.clerk.revoked == ["inv_0"]


def _envelope(invitations: Invitations, person: UUID, **changes: Any) -> Envelope:
    values: dict[str, Any] = {
        "event_id": invitations.events(SEND_EVENT)[-1].id,
        "organization_id": invitations.world.organization_id,
        "record_id": invitations.row(person).id,
        "attempt": 1,
    }
    return Envelope(**(values | changes))


def test_two_workers_send_one_email(invitations: Invitations) -> None:
    person = invitations.technician()
    invitations.invite(person)
    # Another message for the same invitation arrives while the first is being handled.
    second = _envelope(invitations, person, event_id=uuid4())

    _after_clerk_created_it(invitations, lambda: send_invitation(invitations.services, second))
    invitations.work()
    invitations.later()
    invitations.work()

    assert len(invitations.clerk.sent) == 1
    assert invitations.row(person).status is InvitationStatus.SENT


def test_a_message_that_comes_twice_is_handled_once(invitations: Invitations) -> None:
    person = invitations.technician()
    invitations.invite(person)
    invitations.clerk.available = False
    envelope = _envelope(invitations, person)

    for _ in range(3):
        send_invitation(invitations.services, envelope)

    # One plan for the next attempt, not three.
    assert len(invitations.events(SEND_EVENT)) == 2
    with invitations.session_factory() as session:
        receipts = session.scalar(
            select(func.count())
            .select_from(EventReceipt)
            .where(EventReceipt.event_id == envelope.event_id)
        )
    assert receipts == 1


def test_a_message_with_another_organization_is_refused(
    invitations: Invitations, org_b: World
) -> None:
    person = invitations.technician()
    invitations.invite(person)

    with pytest.raises(NotFoundError):
        send_invitation(
            invitations.services,
            _envelope(invitations, person, organization_id=org_b.organization_id),
        )

    assert not invitations.clerk.sent


def test_a_worker_that_died_is_replaced_after_its_claim(invitations: Invitations) -> None:
    person = invitations.technician()
    invitations.invite(person)
    now = datetime.now(UTC)
    invitations.change(person, claimed_by="dead", claimed_until=now + CLAIM_TIME)

    invitations.work()
    assert not invitations.clerk.sent
    invitations.change(person, claimed_until=now - timedelta(seconds=1))
    invitations.later()
    invitations.work()

    assert invitations.row(person).status is InvitationStatus.SENT


@pytest.mark.parametrize("what", ["technician", "customer", "person"])
def test_nobody_gets_an_email_after_they_were_switched_off(
    invitations: Invitations, what: str
) -> None:
    person = invitations.contact() if what == "customer" else invitations.technician()
    invitations.invite(person)
    with invitations.session_factory.begin() as session:
        if what == "technician":
            statement = update(TechnicianProfile).where(TechnicianProfile.user_id == person)
            session.execute(statement.values(status=TechnicianStatus.INACTIVE))
        elif what == "customer":
            account = session.get_one(CustomerAccount, invitations.world.ids[CustomerAccount])
            account.status = CustomerAccountStatus.INACTIVE
        else:
            session.get_one(User, person).status = UserStatus.DISABLED

    invitations.work()

    assert not invitations.clerk.sent
    assert invitations.row(person).status is InvitationStatus.REVOKED


# --- Regular work -------------------------------------------------------------------------


def test_invitations_that_were_not_used_expire(invitations: Invitations) -> None:
    old, fresh, revoked = (invitations.sent() for _ in range(3))
    invitations.act("revoke", invitations.row(revoked).id)
    for person in (old, revoked):
        invitations.change(person, expires_at=datetime.now(UTC) - timedelta(minutes=1))

    for _ in range(2):
        expire_invitations(invitations.services)

    assert invitations.row(old).status is InvitationStatus.EXPIRED
    assert invitations.row(fresh).status is InvitationStatus.SENT
    assert invitations.row(revoked).status is InvitationStatus.REVOKED
    assert invitations.audit(old).count("invitation.expired") == 1


def test_forgotten_invitations_are_sent(invitations: Invitations) -> None:
    """The queue was emptied: the event is done, but nobody sends the invitation."""
    lost, fresh, planned = (invitations.technician() for _ in range(3))
    invitations.invite(lost, fresh, planned)
    long_ago = datetime.now(UTC) - timedelta(hours=1)
    for person in (lost, planned):
        invitations.change(person, updated_at=long_ago)
    with invitations.session_factory.begin() as session:
        session.execute(
            update(OutboxEvent)
            .where(
                OutboxEvent.aggregate_type == INVITATION,
                OutboxEvent.aggregate_id == invitations.row(lost).id,
            )
            .values(status=OutboxStatus.DISPATCHED, dispatched_at=long_ago)
        )

    for _ in range(2):
        resume_invitations(invitations.services)

    events = [event.aggregate_id for event in invitations.events(SEND_EVENT)]
    assert len(events) == 4
    assert events.count(invitations.row(lost).id) == 2
    invitations.work()
    assert len(invitations.clerk.sent) == 3
