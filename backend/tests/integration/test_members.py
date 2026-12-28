"""Staff roles and access: who may change them, and what can never happen (Doc 04 §12)."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx2 import Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.domain.organizations.enums import MembershipStatus, Role, UserStatus
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.models import (
    AuditEvent,
    OrganizationMember,
    TechnicianAssignment,
    User,
)
from tests.integration.signin import call, error_code, invite
from tests.integration.world import World, typed_reason

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
PATH = "/api/v1/admin/members"


def _member(session_factory: Factory, user_id: UUID) -> OrganizationMember:
    with session_factory() as session:
        return session.scalars(
            select(OrganizationMember).where(OrganizationMember.user_id == user_id)
        ).one()


def _add_admin(session_factory: Factory, world: World) -> UUID:
    added = invite(session_factory, world, membership=MembershipStatus.ACTIVE)
    with session_factory.begin() as session:
        session.get_one(User, added.user_id).status = UserStatus.ACTIVE
    return _member(session_factory, added.user_id).id


def _finish_assignments(session_factory: Factory, world: World) -> None:
    with session_factory.begin() as session:
        session.execute(
            update(TechnicianAssignment)
            .where(TechnicianAssignment.organization_id == world.organization_id)
            .values(status=AssignmentStatus.COMPLETED)
        )


def _change(
    app: FastAPI, world: World, member_id: UUID, *, caller: Role = Role.ADMIN, **body: Any
) -> Response:
    return call(
        app,
        world.clerk[caller],
        f"{PATH}/{member_id}",
        method="PATCH",
        json={"expected_version": 1, "reason": "Moved team", **body},
    )


def _audit(session_factory: Factory, member_id: UUID) -> list[AuditEvent]:
    with session_factory() as session:
        return list(
            session.scalars(
                select(AuditEvent)
                .where(AuditEvent.resource_id == member_id)
                .order_by(AuditEvent.created_at)
            )
        )


def test_an_admin_sees_only_their_own_staff(
    signed_in_app: FastAPI, org_a: World, org_b: World
) -> None:
    page = call(signed_in_app, org_a.clerk[Role.ADMIN], PATH).json()

    assert {item["user_id"] for item in page["items"]} == {
        str(org_a.admin_id),
        str(org_a.technician_user_id),
    }
    assert page["next_cursor"] is None


def test_pages_follow_each_other(signed_in_app: FastAPI, org_a: World) -> None:
    admin = org_a.clerk[Role.ADMIN]
    first = call(signed_in_app, admin, f"{PATH}?limit=1").json()
    second = call(signed_in_app, admin, f"{PATH}?limit=1&cursor={first['next_cursor']}").json()

    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert second["next_cursor"] is None
    broken = call(signed_in_app, admin, f"{PATH}?cursor=%00bad")
    assert error_code(broken) == (422, "VALIDATION_FAILED")


@pytest.mark.parametrize("role", [Role.CUSTOMER, Role.TECHNICIAN])
def test_other_roles_can_neither_look_nor_change(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory, role: Role
) -> None:
    own = _member(session_factory, org_a.technician_user_id)
    denied = (403, "PERMISSION_DENIED")

    assert error_code(call(signed_in_app, org_a.clerk[role], PATH)) == denied
    # A technician making themselves an admin.
    promoted = _change(signed_in_app, org_a, own.id, caller=role, reason="please", role="admin")
    assert error_code(promoted) == denied
    assert _member(session_factory, org_a.technician_user_id).role == "technician"


def test_a_role_change_is_saved_and_audited(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    _finish_assignments(session_factory, org_a)
    member = _member(session_factory, org_a.technician_user_id)
    assert error_code(call(signed_in_app, org_a.clerk[Role.TECHNICIAN], PATH))[0] == 403

    response = _change(signed_in_app, org_a, member.id, reason="Promoted", role="admin")

    assert response.status_code == 200
    assert (response.json()["role"], response.json()["version"]) == ("admin", 2)
    (event,) = _audit(session_factory, member.id)
    assert event.action == "member.role_changed"
    assert event.actor_id == org_a.admin_id
    assert typed_reason(session_factory, event) == "Promoted"
    assert event.changes == {
        "user_id": str(org_a.technician_user_id),
        "role": {"old": "technician", "new": "admin"},
    }
    # It applies to their very next request.
    assert call(signed_in_app, org_a.clerk[Role.TECHNICIAN], PATH).status_code == 200


def test_switching_access_off_and_on_again(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    _finish_assignments(session_factory, org_a)
    member = _member(session_factory, org_a.technician_user_id)
    technician = org_a.clerk[Role.TECHNICIAN]

    assert _change(signed_in_app, org_a, member.id, status="inactive").status_code == 200
    assert error_code(call(signed_in_app, technician)) == (403, "ORGANIZATION_ACCESS_DENIED")
    again = _change(signed_in_app, org_a, member.id, status="active", expected_version=2)
    assert again.status_code == 200
    assert call(signed_in_app, technician).status_code == 200

    actions = [event.action for event in _audit(session_factory, member.id)]
    assert actions == ["member.status_changed"] * 2


@pytest.mark.parametrize("change", [{"status": "inactive"}, {"role": "technician"}], ids=str)
def test_the_last_active_admin_stays(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory, change: dict[str, Any]
) -> None:
    member = _member(session_factory, org_a.admin_id)
    invite(session_factory, org_a)  # An admin who has not signed in does not count.

    def attempt() -> Response:
        return _change(signed_in_app, org_a, member.id, reason="Leaving", **change)

    assert error_code(attempt()) == (409, "LAST_ACTIVE_ADMIN")
    assert not _audit(session_factory, member.id)

    _add_admin(session_factory, org_a)
    assert attempt().status_code == 200


def test_a_disabled_admin_does_not_count(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    other = _add_admin(session_factory, org_a)
    with session_factory.begin() as session:
        member = session.get_one(OrganizationMember, other)
        session.get_one(User, member.user_id).status = UserStatus.DISABLED
    own = _member(session_factory, org_a.admin_id)

    refused = _change(signed_in_app, org_a, own.id, status="inactive")

    assert error_code(refused) == (409, "LAST_ACTIVE_ADMIN")


def test_two_admins_removing_each_other_leave_one(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    first, second = _member(session_factory, org_a.admin_id).id, _add_admin(session_factory, org_a)

    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda member_id: _change(signed_in_app, org_a, member_id, status="inactive"),
                [first, second],
            )
        )

    # The slower request finds one admin left, or that the caller is no longer one.
    assert sorted(response.status_code for response in results) in ([200, 403], [200, 409])
    with session_factory() as session:
        statuses = [session.get_one(OrganizationMember, i).status for i in (first, second)]
    assert statuses.count(MembershipStatus.ACTIVE) == 1


@pytest.mark.parametrize("status", [AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE])
@pytest.mark.parametrize("change", [{"status": "inactive"}, {"role": "admin"}], ids=str)
def test_a_technician_with_open_work_stays_a_technician(
    signed_in_app: FastAPI,
    org_a: World,
    session_factory: Factory,
    status: AssignmentStatus,
    change: dict[str, Any],
) -> None:
    with session_factory.begin() as session:
        session.get_one(TechnicianAssignment, org_a.ids[TechnicianAssignment]).status = status
    member = _member(session_factory, org_a.technician_user_id)

    response = _change(signed_in_app, org_a, member.id, reason="Leaving", **change)

    assert error_code(response) == (409, "TECHNICIAN_HAS_OPEN_ASSIGNMENTS")
    assert response.json()["error"]["details"] == {"work_orders": ["WO-1"]}


def test_an_invited_member_cannot_be_activated_by_an_admin(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    invited = invite(session_factory, org_a)
    member = _member(session_factory, invited.user_id)

    response = _change(signed_in_app, org_a, member.id, status="active")

    assert error_code(response) == (409, "INVALID_STATE_TRANSITION")


def test_an_old_version_is_refused(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    member = _member(session_factory, org_a.technician_user_id)

    response = _change(signed_in_app, org_a, member.id, status="inactive", expected_version=9)

    assert error_code(response) == (409, "STALE_VERSION")


def test_nothing_to_change_writes_nothing(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory
) -> None:
    member = _member(session_factory, org_a.technician_user_id)

    response = _change(signed_in_app, org_a, member.id, status="active")

    assert (response.status_code, response.json()["version"]) == (200, 1)
    assert not _audit(session_factory, member.id)


def test_another_organizations_member_looks_missing(
    signed_in_app: FastAPI, org_a: World, org_b: World, session_factory: Factory
) -> None:
    foreign = _member(session_factory, org_b.technician_user_id)

    refused = _change(signed_in_app, org_a, foreign.id, status="inactive")
    unknown = _change(signed_in_app, org_a, uuid4(), status="inactive")

    assert error_code(refused) == error_code(unknown) == (404, "NOT_FOUND")
    assert _member(session_factory, org_b.technician_user_id).status is MembershipStatus.ACTIVE


@pytest.mark.parametrize("field", ["organization_id", "actor_id", "user_id", "permissions"])
def test_identity_fields_in_the_body_are_refused(
    signed_in_app: FastAPI, org_a: World, org_b: World, session_factory: Factory, field: str
) -> None:
    member = _member(session_factory, org_a.technician_user_id)

    extra: dict[str, Any] = {field: str(org_b.organization_id)}
    response = _change(signed_in_app, org_a, member.id, status="inactive", **extra)

    assert error_code(response) == (400, "INVALID_REQUEST")
    assert _member(session_factory, org_a.technician_user_id).version == 1


def test_identity_headers_are_ignored(signed_in_app: FastAPI, org_a: World, org_b: World) -> None:
    claims = {
        "X-Role": "admin",
        "X-User-Id": str(org_a.admin_id),
        "X-Actor-Id": str(org_a.admin_id),
        "X-Permissions": "user:manage",
    }

    response = call(signed_in_app, org_a.clerk[Role.TECHNICIAN], PATH, headers=claims)

    assert error_code(response) == (403, "PERMISSION_DENIED")


@pytest.mark.parametrize(
    "body",
    [
        {"reason": "  "},
        {"reason": "x" * 501},
        {"status": "invited"},
        {"role": "customer"},
        {"role": None, "status": None},
        {"expected_version": 0},
    ],
    ids=str,
)
def test_bad_input_is_refused(
    signed_in_app: FastAPI, org_a: World, session_factory: Factory, body: dict[str, Any]
) -> None:
    member = _member(session_factory, org_a.technician_user_id)

    response = _change(signed_in_app, org_a, member.id, **{"role": "technician", **body})

    assert error_code(response) == (422, "VALIDATION_FAILED")
