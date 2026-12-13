"""The operator commands that create the first admin (Doc 04 §12)."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.commands.__main__ import run
from app.common.exceptions import IdentityProviderRejectedError
from app.common.types import ActionSource, ActorType
from app.config import Settings
from app.domain.organizations.enums import InvitationStatus, MembershipStatus, Role, UserStatus
from app.infrastructure.database.models import (
    AuditEvent,
    Organization,
    OrganizationMember,
    User,
    UserInvitation,
)
from app.infrastructure.repositories.reliability import SqlAuditLog
from tests.integration.signin import FakeClerk, call
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


class Bootstrap:
    def __init__(self, settings: Settings, clerk: FakeClerk, session_factory: Factory) -> None:
        self.settings, self.clerk, self.session_factory = settings, clerk, session_factory
        self.name = f"Acme {uuid4().hex[:8]}"
        self.email = f"sara-{uuid4().hex}@example.test"

    def create(self, options: dict[str, str] | None = None) -> int:
        values = {
            "name": self.name,
            "admin-name": "Sara Khan",
            "admin-email": self.email,
            **(options or {}),
        }
        arguments = [part for key, value in values.items() for part in (f"--{key}", value)]
        return self.run("create-organization", *arguments)

    def run(self, *arguments: str) -> int:
        return run(arguments, settings=self.settings, provider=self.clerk)

    def rows(self, model: Any) -> list[Any]:
        """Rows of the organization that this test creates."""
        with self.session_factory() as session:
            ids = select(Organization.id).where(Organization.name == self.name)
            return list(session.scalars(select(model).where(model.organization_id.in_(ids))))

    def invitation(self) -> UserInvitation:
        (invitation,) = self.rows(UserInvitation)
        assert isinstance(invitation, UserInvitation)
        return invitation


@pytest.fixture
def bootstrap(db_settings: Settings, clerk: FakeClerk, session_factory: Factory) -> Bootstrap:
    return Bootstrap(db_settings, clerk, session_factory)


def _everything(session_factory: Factory) -> dict[str, int]:
    models = (Organization, User, OrganizationMember, UserInvitation, AuditEvent)
    with session_factory() as session:
        return {
            model.__name__: session.scalar(select(func.count()).select_from(model)) or 0
            for model in models
        }


def test_the_first_admin_is_created_invited_and_can_sign_in(
    bootstrap: Bootstrap, clerk: FakeClerk, signed_in_app: FastAPI
) -> None:
    assert bootstrap.create({"admin-email": f"  {bootstrap.email.upper()} "}) == 0

    (member,) = bootstrap.rows(OrganizationMember)
    assert (member.role, member.status) == ("admin", MembershipStatus.INVITED)
    invitation = bootstrap.invitation()
    assert (invitation.email, invitation.role) == (bootstrap.email, Role.ADMIN)
    assert invitation.status is InvitationStatus.SENT
    assert invitation.sent_at and invitation.expires_at
    assert (invitation.expires_at - invitation.sent_at).days == 14
    assert clerk.sent == [
        {
            "email": bootstrap.email,
            "redirect_url": "http://localhost:5173/accept-invitation",
            "expires_in_days": 14,
        }
    ]
    events = {event.action: event for event in bootstrap.rows(AuditEvent)}
    assert set(events) == {"organization.created", "invitation.created", "invitation.sent"}
    assert {(e.actor_type, e.source) for e in events.values()} == {
        (ActorType.SYSTEM, ActionSource.COMMAND)
    }

    clerk.emails["user_sara"] = bootstrap.email
    me = call(signed_in_app, "user_sara").json()
    assert (me["roles"], me["user"]["display_name"]) == (["admin"], "Sara Khan")


@pytest.mark.parametrize(
    "options",
    [
        {"admin-email": "not-an-email"},
        {"name": "   "},
        {"admin-name": " "},
        {"time-zone": "Mars/Olympus"},
        {"time-zone": "../../etc/passwd"},
    ],
    ids=str,
)
def test_bad_input_changes_nothing(
    bootstrap: Bootstrap, clerk: FakeClerk, session_factory: Factory, options: dict[str, str]
) -> None:
    before = _everything(session_factory)

    assert bootstrap.create(options) == 1

    assert _everything(session_factory) == before
    assert not clerk.sent


def test_a_failure_in_the_middle_leaves_nothing_behind(
    bootstrap: Bootstrap,
    clerk: FakeClerk,
    session_factory: Factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The audit event is the last write, after the organization, person, and invitation."""
    before = _everything(session_factory)

    def fail(*_: object, **__: object) -> None:
        raise RuntimeError("the server stopped")

    with monkeypatch.context() as patch, pytest.raises(RuntimeError):
        patch.setattr(SqlAuditLog, "record", fail)
        bootstrap.create()

    assert _everything(session_factory) == before
    assert not clerk.sent


def test_running_it_twice_does_not_create_a_second_organization(
    bootstrap: Bootstrap, session_factory: Factory, capsys: pytest.CaptureFixture[str]
) -> None:
    bootstrap.create()
    before = _everything(session_factory)

    assert bootstrap.create({"name": bootstrap.name.upper()}) == 1

    assert "already exists" in capsys.readouterr().err
    assert _everything(session_factory) == before


def test_when_clerk_is_down_the_invitation_can_be_sent_later(
    bootstrap: Bootstrap, clerk: FakeClerk, capsys: pytest.CaptureFixture[str]
) -> None:
    clerk.available = False
    assert bootstrap.create() == 1
    invitation = bootstrap.invitation()
    assert invitation.status is InvitationStatus.PENDING_SEND
    assert f"send-invitation {invitation.id}" in capsys.readouterr().err

    clerk.available = True
    assert bootstrap.run("send-invitation", str(invitation.id)) == 0
    assert bootstrap.invitation().status is InvitationStatus.SENT


def test_a_lost_answer_does_not_cause_a_second_email(
    bootstrap: Bootstrap, clerk: FakeClerk
) -> None:
    clerk.lose_next_answer = True
    assert bootstrap.create() == 1

    assert bootstrap.run("send-invitation", str(bootstrap.invitation().id)) == 0

    assert len(clerk.sent) == 1
    assert bootstrap.invitation().clerk_invitation_id == "inv_0"


def test_a_permanent_refusal_is_recorded_and_can_be_retried(
    bootstrap: Bootstrap, clerk: FakeClerk
) -> None:
    clerk.create_error = IdentityProviderRejectedError(details={"error_class": "bad_email"})
    assert bootstrap.create() == 1
    failed = bootstrap.invitation()
    assert (failed.status, failed.last_error_class) == (InvitationStatus.FAILED, "bad_email")

    clerk.create_error = None
    assert bootstrap.run("send-invitation", str(failed.id)) == 0
    sent = bootstrap.invitation()
    assert (sent.status, sent.last_error_class) == (InvitationStatus.SENT, None)


def test_only_an_expired_invitation_is_sent_again(
    bootstrap: Bootstrap, clerk: FakeClerk, session_factory: Factory
) -> None:
    bootstrap.create()
    invitation_id = str(bootstrap.invitation().id)
    assert bootstrap.run("send-invitation", invitation_id) == 1
    assert len(clerk.sent) == 1

    with session_factory.begin() as session:
        session.execute(
            update(UserInvitation)
            .where(UserInvitation.id == UUID(invitation_id))
            .values(expires_at=func.now())
        )
    clerk.invitations.clear()  # It has expired at Clerk too.
    assert bootstrap.run("send-invitation", invitation_id) == 0
    assert len(clerk.sent) == 2
    assert bootstrap.invitation().resend_count == 1


def test_an_unknown_invitation_is_an_error(bootstrap: Bootstrap) -> None:
    assert bootstrap.run("send-invitation", str(uuid4())) == 1


def test_someone_who_already_signs_in_needs_no_email(
    bootstrap: Bootstrap,
    clerk: FakeClerk,
    signed_in_app: FastAPI,
    org_a: World,
    session_factory: Factory,
) -> None:
    with session_factory() as session:
        email = session.get_one(User, org_a.admin_id).email

    assert bootstrap.create({"admin-email": email}) == 0

    assert not clerk.sent
    assert bootstrap.invitation().status is InvitationStatus.SENT
    clerk.emails[org_a.clerk[Role.ADMIN]] = email
    assert len(call(signed_in_app, org_a.clerk[Role.ADMIN]).json()["organizations"]) == 2


def test_a_disabled_person_cannot_become_the_first_admin(
    bootstrap: Bootstrap, org_a: World, session_factory: Factory
) -> None:
    with session_factory.begin() as session:
        user = session.get_one(User, org_a.admin_id)
        user.status = UserStatus.DISABLED
        email = user.email
    before = _everything(session_factory)

    assert bootstrap.create({"admin-email": email}) == 1
    assert _everything(session_factory) == before


def test_without_a_clerk_key_nothing_is_created(
    db_settings: Settings, session_factory: Factory
) -> None:
    settings = db_settings.model_copy(update={"clerk_secret_key": None})
    before = _everything(session_factory)

    code = run(
        ["create-organization", "--name", "X", "--admin-name", "Y", "--admin-email", "y@x.test"],
        settings=settings,
    )

    assert code == 1
    assert _everything(session_factory) == before
