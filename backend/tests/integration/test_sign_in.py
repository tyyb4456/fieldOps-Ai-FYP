"""From a Clerk token to a trusted actor (Doc 04 §3 to §6)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.permissions import permissions_for
from app.config import Settings
from app.domain.organizations.enums import (
    InvitationStatus,
    MembershipStatus,
    OrganizationStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.infrastructure.database.models import (
    AuditEvent,
    CustomerAccount,
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    TechnicianProfile,
    User,
    UserInvitation,
)
from app.main import create_app
from tests.clerk import SigningKey, claims, sign
from tests.integration.signin import KEY, FakeClerk, Invited, call, error_code, invite
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]

NOT_PROVISIONED = (403, "ACCOUNT_NOT_PROVISIONED")
DENIED = (403, "ORGANIZATION_ACCESS_DENIED")


def _user_count(session_factory: Factory) -> int:
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(User)) or 0


def _user(session_factory: Factory, user_id: UUID) -> User:
    with session_factory() as session:
        return session.get_one(User, user_id)


def _invitation(session_factory: Factory, invitation_id: UUID) -> UserInvitation:
    with session_factory() as session:
        return session.get_one(UserInvitation, invitation_id)


def _accepted_events(session_factory: Factory, invited: Invited) -> list[AuditEvent]:
    with session_factory() as session:
        return list(
            session.scalars(
                select(AuditEvent).where(
                    AuditEvent.action == "invitation.accepted",
                    AuditEvent.resource_id == invited.invitation_id,
                )
            )
        )


# ------------------------------------------------------------------ tokens


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Bearer not-a-token",
        "Basic dXNlcjpwYXNz",
        f"Bearer {sign(KEY, claims(exp=1))}",
        f"Bearer {sign(SigningKey.new(), claims())}",
    ],
)
def test_requests_without_a_valid_token_are_401(
    signed_in_app: FastAPI, clerk: FakeClerk, authorization: str | None
) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}
    with TestClient(signed_in_app) as client:
        for path in ("/api/v1/me", "/api/v1/admin/members"):
            response = client.get(path, headers=headers)
            assert error_code(response) == (401, "AUTHENTICATION_REQUIRED")
    assert clerk.lookups == 0


def test_without_clerk_settings_the_app_starts_and_refuses_everyone(db_settings: Settings) -> None:
    """CI has no Clerk keys."""
    app = create_app(db_settings)

    assert error_code(call(app, "user_1")) == (503, "SERVICE_UNAVAILABLE")
    with TestClient(app) as client:
        assert client.get("/api/v1/me").status_code == 401
        assert client.get("/health/live").status_code == 200


# ------------------------------------------------------------------ GET /me


@pytest.mark.parametrize("role", Role)
def test_me_describes_the_person(signed_in_app: FastAPI, org_a: World, role: Role) -> None:
    response = call(signed_in_app, org_a.clerk[role])

    assert response.status_code == 200
    me = response.json()
    assert me["active_organization_id"] == str(org_a.organization_id)
    assert [org["id"] for org in me["organizations"]] == [str(org_a.organization_id)]
    assert me["roles"] == [role]
    assert set(me["permissions"]) == permissions_for([role])
    assert bool(me["customer_accounts"]) == (role is Role.CUSTOMER)
    assert (me["technician_profile_id"] is not None) == (role is Role.TECHNICIAN)
    assert "user_" not in response.text  # The Clerk ID stays on the server.


def test_known_people_do_not_cause_calls_to_clerk(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World
) -> None:
    for _ in range(3):
        assert call(signed_in_app, org_a.clerk[Role.ADMIN]).status_code == 200

    assert clerk.lookups == 0


# ------------------------------------------------------------------ strangers


def test_a_stranger_is_refused_and_no_user_is_created(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    clerk.emails["user_stranger"] = "stranger@example.test"
    before = _user_count(session_factory)

    for path in ("/api/v1/me", "/api/v1/admin/members"):
        response = call(signed_in_app, "user_stranger", path)
        assert error_code(response) == NOT_PROVISIONED
        assert "stranger@example.test" not in response.text

    assert _user_count(session_factory) == before


def test_a_clerk_outage_is_503_for_unknown_people_only(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    clerk.available = False

    assert error_code(call(signed_in_app, "user_new")) == (503, "SERVICE_UNAVAILABLE")
    assert call(signed_in_app, org_a.clerk[Role.ADMIN]).status_code == 200


# ------------------------------------------------------------------ invitations


@pytest.mark.parametrize("role", Role)
def test_an_invited_person_is_linked_on_the_first_request(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory, role: Role
) -> None:
    invited = invite(session_factory, org_a, role)
    clerk.emails[invited.clerk_user_id] = invited.email

    for _ in range(2):
        response = call(signed_in_app, invited.clerk_user_id)
        assert response.status_code == 200
        assert response.json()["roles"] == [role]
        assert response.json()["user"]["id"] == str(invited.user_id)

    assert clerk.lookups == 1
    user = _user(session_factory, invited.user_id)
    assert (user.clerk_user_id, user.status) == (invited.clerk_user_id, UserStatus.ACTIVE)
    invitation = _invitation(session_factory, invited.invitation_id)
    assert invitation.status is InvitationStatus.ACCEPTED
    (event,) = _accepted_events(session_factory, invited)
    assert (event.actor_id, event.organization_id) == (invited.user_id, org_a.organization_id)
    assert event.request_id


def test_any_endpoint_links_the_account(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    invited = invite(session_factory, org_a, Role.ADMIN)
    clerk.emails[invited.clerk_user_id] = invited.email

    response = call(signed_in_app, invited.clerk_user_id, "/api/v1/admin/members")

    assert response.status_code == 200


@pytest.mark.parametrize(
    "invitation",
    [
        {"expires_in": timedelta(seconds=-1)},
        {"status": InvitationStatus.REVOKED},
        {"status": InvitationStatus.ACCEPTED},
        {"status": InvitationStatus.EXPIRED},
        {"status": InvitationStatus.PENDING_SEND},
        {"status": InvitationStatus.FAILED},
        {"membership": MembershipStatus.INACTIVE},
    ],
    ids=str,
)
def test_an_invitation_that_is_not_open_links_nobody(
    signed_in_app: FastAPI,
    clerk: FakeClerk,
    org_a: World,
    session_factory: Factory,
    invitation: dict[str, object],
) -> None:
    invited = invite(session_factory, org_a, **invitation)  # type: ignore[arg-type]
    clerk.emails[invited.clerk_user_id] = invited.email

    assert error_code(call(signed_in_app, invited.clerk_user_id)) == NOT_PROVISIONED
    user = _user(session_factory, invited.user_id)
    assert (user.clerk_user_id, user.status) == (None, UserStatus.INVITED)
    assert not _accepted_events(session_factory, invited)


def test_an_unverified_or_different_email_links_nobody(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    invited = invite(session_factory, org_a)

    # The client's word for it does not count.
    unverified = call(
        signed_in_app,
        invited.clerk_user_id,
        headers={"X-User-Email": invited.email, "X-Invitation-Id": str(invited.invitation_id)},
    )
    clerk.emails["user_other"] = f"x{invited.email}"

    assert error_code(unverified) == NOT_PROVISIONED
    assert error_code(call(signed_in_app, "user_other")) == NOT_PROVISIONED
    assert _user(session_factory, invited.user_id).clerk_user_id is None


def test_a_second_clerk_account_cannot_take_over_a_linked_person(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, org_b: World, session_factory: Factory
) -> None:
    """Even with the same verified email and a new open invitation."""
    email = _user(session_factory, org_a.admin_id).email
    invite(session_factory, org_b, existing_user_id=org_a.admin_id)
    clerk.emails["user_thief"] = email

    assert error_code(call(signed_in_app, "user_thief")) == NOT_PROVISIONED
    assert _user(session_factory, org_a.admin_id).clerk_user_id == org_a.clerk[Role.ADMIN]


def _together(
    app: FastAPI, clerk: FakeClerk, first: str, second: str
) -> list[tuple[int, str | None]]:
    """Both requests know the verified email before either one links the account."""
    barrier = Barrier(2, timeout=10)
    clerk.on_call = barrier.wait

    def request(clerk_user_id: str) -> tuple[int, str | None]:
        response = call(app, clerk_user_id)
        return response.status_code, response.json().get("error", {}).get("code")

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(request, [first, second]))


def test_two_first_requests_at_the_same_time_link_once(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    invited = invite(session_factory, org_a)
    clerk.emails[invited.clerk_user_id] = invited.email

    results = _together(signed_in_app, clerk, invited.clerk_user_id, invited.clerk_user_id)

    assert results == [(200, None), (200, None)]
    assert len(_accepted_events(session_factory, invited)) == 1


def test_two_clerk_accounts_at_the_same_time_link_one(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    invited = invite(session_factory, org_a)
    clerk.emails.update({"user_x": invited.email, "user_y": invited.email})

    results = _together(signed_in_app, clerk, "user_x", "user_y")

    assert sorted(results, key=str) == [(200, None), NOT_PROVISIONED]
    assert len(_accepted_events(session_factory, invited)) == 1


def test_clerk_is_never_called_inside_a_transaction(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    invited = invite(session_factory, org_a)
    clerk.emails[invited.clerk_user_id] = invited.email
    engine: Engine = signed_in_app.state.engine
    connections_in_use: list[int] = []
    clerk.on_call = lambda: connections_in_use.append(engine.pool.checkedout())  # type: ignore[attr-defined]

    assert call(signed_in_app, invited.clerk_user_id).status_code == 200
    assert connections_in_use == [0]


# ------------------------------------------------------------------ several organizations


def test_invitations_from_two_organizations_are_both_accepted(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, org_b: World, session_factory: Factory
) -> None:
    first = invite(session_factory, org_a, Role.ADMIN)
    invite(session_factory, org_b, Role.CUSTOMER, existing_user_id=first.user_id)
    clerk.emails[first.clerk_user_id] = first.email

    me = call(signed_in_app, first.clerk_user_id).json()

    # Nothing is chosen for them, and nothing is mixed.
    assert {org["id"]: org["roles"] for org in me["organizations"]} == {
        str(org_a.organization_id): ["admin"],
        str(org_b.organization_id): ["customer"],
    }
    assert (me["active_organization_id"], me["roles"], me["permissions"]) == (None, [], [])

    chosen = call(signed_in_app, first.clerk_user_id, organization_id=org_b.organization_id).json()
    assert chosen["roles"] == ["customer"]

    def members(organization_id: UUID | None) -> tuple[int, str]:
        response = call(
            signed_in_app,
            first.clerk_user_id,
            "/api/v1/admin/members",
            organization_id=organization_id,
        )
        return (200, "") if response.status_code == 200 else error_code(response)

    assert members(None) == (400, "ORGANIZATION_REQUIRED")
    assert members(org_a.organization_id) == (200, "")
    # An admin in one organization is not an admin in the other.
    assert members(org_b.organization_id) == (403, "PERMISSION_DENIED")


def test_a_known_person_joins_another_organization_at_me(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, org_b: World, session_factory: Factory
) -> None:
    clerk_user_id = org_a.clerk[Role.ADMIN]
    clerk.emails[clerk_user_id] = _user(session_factory, org_a.admin_id).email
    invite(session_factory, org_b, existing_user_id=org_a.admin_id)

    clerk.available = False  # An outage must not lock them out of organization A.
    assert len(call(signed_in_app, clerk_user_id).json()["organizations"]) == 1
    clerk.available = True

    assert len(call(signed_in_app, clerk_user_id).json()["organizations"]) == 2


@pytest.mark.parametrize("requested", ["", "nonsense", "00000000-0000-0000-0000-000000000000"])
def test_unknown_organizations_are_refused(
    signed_in_app: FastAPI, org_a: World, requested: str
) -> None:
    response = call(signed_in_app, org_a.clerk[Role.ADMIN], organization_id=requested)

    assert error_code(response) == DENIED


def test_someone_elses_organization_is_refused_like_an_unknown_one(
    signed_in_app: FastAPI, org_a: World, org_b: World
) -> None:
    def ask(organization_id: UUID) -> dict[str, object]:
        response = call(signed_in_app, org_a.clerk[Role.ADMIN], organization_id=organization_id)
        assert error_code(response) == DENIED
        error: dict[str, object] = response.json()["error"]
        return {**error, "request_id": None}

    assert ask(org_b.organization_id) == ask(uuid4())


# ------------------------------------------------------------------ switched off


def test_a_disabled_person_is_refused_on_the_next_request(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    clerk_user_id = org_a.clerk[Role.ADMIN]
    assert call(signed_in_app, clerk_user_id).status_code == 200
    with session_factory.begin() as session:
        session.get_one(User, org_a.admin_id).status = UserStatus.DISABLED

    for path in ("/api/v1/me", "/api/v1/admin/members"):
        assert error_code(call(signed_in_app, clerk_user_id, path)) == (403, "ACCOUNT_DISABLED")


def test_a_disabled_person_cannot_return_through_an_invitation(
    signed_in_app: FastAPI, clerk: FakeClerk, org_a: World, session_factory: Factory
) -> None:
    invited = invite(session_factory, org_a)
    clerk.emails[invited.clerk_user_id] = invited.email
    with session_factory.begin() as session:
        session.get_one(User, invited.user_id).status = UserStatus.DISABLED

    assert error_code(call(signed_in_app, invited.clerk_user_id)) == NOT_PROVISIONED


@pytest.mark.parametrize("role", Role)
@pytest.mark.parametrize("status", [MembershipStatus.INACTIVE, MembershipStatus.INVITED])
def test_a_membership_that_is_not_active_gives_no_access(
    signed_in_app: FastAPI,
    org_a: World,
    session_factory: Factory,
    role: Role,
    status: MembershipStatus,
) -> None:
    with session_factory.begin() as session:
        for model in (OrganizationMember, CustomerAccountMember):
            session.execute(
                update(model)
                .where(model.organization_id == org_a.organization_id)
                .values(status=status)
            )

    assert error_code(call(signed_in_app, org_a.clerk[role])) == DENIED
    named = call(signed_in_app, org_a.clerk[role], organization_id=org_a.organization_id)
    assert error_code(named) == DENIED


def test_an_inactive_organization_gives_no_access(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    with session_factory.begin() as session:
        organization = session.get_one(Organization, org_a.organization_id)
        organization.status = OrganizationStatus.INACTIVE

    assert error_code(call(signed_in_app, org_a.clerk[Role.ADMIN])) == DENIED


def test_staff_and_customer_roles_combine_in_one_organization(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    with session_factory.begin() as session:
        session.add(
            CustomerAccountMember(
                organization_id=org_a.organization_id,
                customer_account_id=org_a.ids[CustomerAccount],
                user_id=org_a.technician_user_id,
                status=MembershipStatus.ACTIVE,
            )
        )

    me = call(signed_in_app, org_a.clerk[Role.TECHNICIAN]).json()

    assert me["roles"] == ["customer", "technician"]
    assert me["technician_profile_id"] == str(org_a.ids[TechnicianProfile])
    assert set(me["permissions"]) == permissions_for([Role.CUSTOMER, Role.TECHNICIAN])


def test_a_role_change_applies_to_the_next_request(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    clerk_user_id = org_a.clerk[Role.ADMIN]
    assert call(signed_in_app, clerk_user_id, "/api/v1/admin/members").status_code == 200
    with session_factory.begin() as session:
        session.execute(
            update(OrganizationMember)
            .where(OrganizationMember.user_id == org_a.admin_id)
            .values(role=StaffRole.TECHNICIAN)
        )

    refused = call(signed_in_app, clerk_user_id, "/api/v1/admin/members")

    assert error_code(refused) == (403, "PERMISSION_DENIED")
