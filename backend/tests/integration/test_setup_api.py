"""The setup API of the admin screens, and a technician's own time off (Doc 09 §26), over HTTP."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.errors import ErrorResponse
from app.domain.organizations.enums import InvitationStatus, Role
from app.domain.work_orders.enums import AssignmentStatus, WorkOrderStatus
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.models import (
    Asset,
    AssetType,
    AuditEvent,
    CustomerAccount,
    CustomerAccountMember,
    ServiceRegion,
    Skill,
    TechnicianAssignment,
    TechnicianProfile,
    TechnicianTimeOff,
    UserInvitation,
    WorkOrder,
)
from tests.integration.signin import error_code, invite
from tests.integration.test_intake import Http, key
from tests.integration.world import World, typed_reason

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
ADMIN = Role.ADMIN
Body = dict[str, Any]


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def _error(response: Any) -> tuple[int, str]:
    """Also checks that the OpenAPI document describes this error."""
    ErrorResponse.model_validate(response.json())
    return error_code(response)


def _wrong_fields(response: Any) -> set[str]:
    assert response.status_code == 422, response.json()
    return {field["field"] for field in response.json()["error"]["details"]["fields"]}


def _in(days: float) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def _paths(world: World) -> dict[str, str]:
    return {
        "skill": str(world.ids[Skill]),
        "region": str(world.ids[ServiceRegion]),
        "asset_type": str(world.ids[AssetType]),
        "technician": str(world.ids[TechnicianProfile]),
        "time_off": str(world.ids[TechnicianTimeOff]),
        "customer": str(world.ids[CustomerAccount]),
        "contact": str(world.customer_id),
        "asset": str(world.ids[Asset]),
    }


# --- Every change -------------------------------------------------------------------------


@dataclass(frozen=True)
class Create:
    path: str
    body: Callable[[World], Body]
    # What is created: exactly one, however often the request is sent.
    model: type[TenantBase]
    # A changed value that makes it another request.
    other: Body
    bad: Body
    role: Role = ADMIN


def _time_off(_: World) -> Body:
    return {"starts_at": _START, "ends_at": _END, "kind": "leave", "note": "Family"}


_START, _END = _in(3), _in(5)
CREATES = {
    "skill": Create(
        "/admin/skills",
        lambda _: {"code": "welding", "name": "Welding", "description": "With gas"},
        Skill,
        {"name": "Other"},
        {"code": "not a code"},
    ),
    "region": Create(
        "/admin/regions",
        lambda _: {"code": "EAST", "name": "East"},
        ServiceRegion,
        {"name": "Other"},
        {"name": " "},
    ),
    "asset type": Create(
        "/admin/asset-types",
        lambda _: {"code": "FAN", "name": "Fan"},
        AssetType,
        {"name": "Other"},
        {"name": "x" * 201},
    ),
    "technician": Create(
        "/admin/technicians",
        lambda world: {
            "employee_ref": "E-7",
            "name": "Nadia Noor",
            "email": f"nadia-{world.organization_id}@example.test",
            "time_zone": "Asia/Karachi",
        },
        TechnicianProfile,
        {"name": "Other"},
        {"email": "nobody"},
    ),
    "technician time off": Create(
        "/admin/technicians/{technician}/time-off",
        _time_off,
        TechnicianTimeOff,
        {"kind": "sick"},
        {"ends_at": _in(1)},
    ),
    "own time off": Create(
        "/technician/time-off",
        _time_off,
        TechnicianTimeOff,
        {"kind": "sick"},
        {"ends_at": _in(1)},
        role=Role.TECHNICIAN,
    ),
    "customer": Create(
        "/admin/customers",
        lambda _: {"account_ref": "C-7", "name": "Globex", "contact_email": "Info@Globex.test"},
        CustomerAccount,
        {"name": "Other"},
        {"contact_email": "nobody"},
    ),
    "contact": Create(
        "/admin/customers/{customer}/contacts",
        lambda world: {"name": "Omar", "email": f"omar-{world.organization_id}@example.test"},
        CustomerAccountMember,
        {"name": "Other"},
        {"email": "nobody"},
    ),
    "asset": Create(
        "/admin/assets",
        lambda world: {
            "customer_account_id": str(world.ids[CustomerAccount]),
            "asset_type_id": str(world.ids[AssetType]),
            "model": "X2",
        },
        Asset,
        {"model": "X3"},
        {"notes": "x" * 1001},
    ),
}


@dataclass(frozen=True)
class Edit:
    method: str
    path: str
    body: Callable[[World], Body]
    bad: Body
    bad_field: str


EDITS = {
    "skill": Edit(
        "PATCH", "/admin/skills/{skill}", lambda _: {"active": False}, {"name": ""}, "name"
    ),
    "region": Edit(
        "PATCH",
        "/admin/regions/{region}",
        lambda _: {"name": "Far north"},
        {"active": None},
        "active",
    ),
    "asset type": Edit(
        "PATCH",
        "/admin/asset-types/{asset_type}",
        lambda _: {"name": "Pumps"},
        {"name": None},
        "name",
    ),
    "asset type skills": Edit(
        "PUT",
        "/admin/asset-types/{asset_type}/skills",
        lambda _: {"skills": []},
        {"skills": [{"skill_id": str(uuid4()), "requirement": "required"}]},
        "skills",
    ),
    "technician": Edit(
        "PATCH",
        "/admin/technicians/{technician}",
        lambda _: {"max_active_jobs": 3},
        {"time_zone": "Mars/Base"},
        "time_zone",
    ),
    "technician skills": Edit(
        "PUT",
        "/admin/technicians/{technician}/skills",
        lambda world: {
            "skills": [
                {
                    "skill_id": str(world.ids[Skill]),
                    "proficiency": "expert",
                    "valid_until": "2030-01-01",
                }
            ]
        },
        {"skills": [{"skill_id": str(uuid4()), "proficiency": "expert"}]},
        "skills",
    ),
    "technician regions": Edit(
        "PUT",
        "/admin/technicians/{technician}/regions",
        lambda _: {"regions": []},
        {"regions": [{"region_id": str(uuid4())}]},
        "regions",
    ),
    "technician work hours": Edit(
        "PUT",
        "/admin/technicians/{technician}/work-hours",
        lambda _: {"work_hours": [{"weekday": 1, "start_time": "08:00", "end_time": "16:00"}]},
        {
            "work_hours": [
                {"weekday": 1, "start_time": "08:00", "end_time": "12:00"},
                {"weekday": 1, "start_time": "11:00", "end_time": "16:00"},
            ]
        },
        "work_hours",
    ),
    "customer": Edit(
        "PATCH",
        "/admin/customers/{customer}",
        lambda _: {"status": "inactive", "reason": "Contract ended"},
        {"account_ref": " "},
        "account_ref",
    ),
    "contact": Edit(
        "PATCH",
        "/admin/customers/{customer}/contacts/{contact}",
        lambda _: {"status": "inactive", "reason": "Left the company"},
        {"reason": " "},
        "reason",
    ),
    "asset": Edit(
        "PATCH",
        "/admin/assets/{asset}",
        lambda _: {"status": "retired"},
        {"asset_type_id": str(uuid4())},
        "asset_type_id",
    ),
}
every_create = pytest.mark.parametrize("create", CREATES.values(), ids=CREATES)
every_edit = pytest.mark.parametrize("edit", EDITS.values(), ids=EDITS)


def _rows(session_factory: Factory, world: World, model: type[TenantBase]) -> int:
    with session_factory() as session:
        statement = (
            select(func.count())
            .select_from(model)
            .where(model.organization_id == world.organization_id)
        )
        return session.scalar(statement) or 0


@every_create
def test_a_repeated_create_makes_one_record(
    http: Http, session_factory: Factory, create: Create
) -> None:
    world = http.world
    path, body, same_key = create.path.format(**_paths(world)), create.body(world), key()
    before = _rows(session_factory, world, create.model)

    first = http(create.role, path, body, key=same_key)
    again = http(create.role, path, body, key=same_key)
    other = http(create.role, path, body | create.other, key=same_key)

    assert first.status_code == 201, first.json()
    assert (again.status_code, again.json()) == (201, first.json())
    assert _error(other) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert _rows(session_factory, world, create.model) == before + 1


@every_create
def test_what_a_create_refuses(http: Http, session_factory: Factory, create: Create) -> None:
    world = http.world
    path, body = create.path.format(**_paths(world)), create.body(world)
    before = _rows(session_factory, world, create.model)

    for role in set(Role) - {create.role}:
        assert _error(http(role, path, body)) == (403, "PERMISSION_DENIED")
    assert _wrong_fields(http(create.role, path, body, headers={})) == {"header.Idempotency-Key"}
    assert _wrong_fields(http(create.role, path, body | create.bad)) == set(create.bad)
    foreign = body | {"organization_id": str(world.organization_id)}
    assert _error(http(create.role, path, foreign))[0] == 400
    assert _rows(session_factory, world, create.model) == before


@every_edit
def test_an_edit_needs_the_version_that_the_admin_saw(http: Http, edit: Edit) -> None:
    path, body = edit.path.format(**_paths(http.world)), edit.body(http.world)

    def send(version: int) -> Any:
        return http(ADMIN, path, body | {"expected_version": version}, method=edit.method)

    changed, stale, repeated = send(1), send(1), send(2)

    assert changed.status_code == 200, changed.json()
    assert (changed.json()["change"], changed.json()["version"]) == ("updated", 2)
    assert _error(stale) == (409, "STALE_VERSION")
    assert stale.json()["error"]["details"]["current_version"] == 2
    assert (repeated.json()["change"], repeated.json()["version"]) == ("unchanged", 2)


@every_edit
def test_what_an_edit_refuses(http: Http, org_b: World, edit: Edit) -> None:
    world = http.world
    path, body = edit.path.format(**_paths(world)), edit.body(world) | {"expected_version": 1}

    for role in (Role.TECHNICIAN, Role.CUSTOMER):
        refused = http(role, path, body, method=edit.method)
        assert _error(refused) == (403, "PERMISSION_DENIED")
    foreign = http(ADMIN, edit.path.format(**_paths(org_b)), body, method=edit.method)
    assert _error(foreign) == (404, "NOT_FOUND")
    no_version = http(ADMIN, path, edit.body(world), method=edit.method)
    assert _wrong_fields(no_version) == {"expected_version"}
    assert _wrong_fields(http(ADMIN, path, body | edit.bad, method=edit.method)) == {edit.bad_field}
    unknown = body | {"organization_id": str(org_b.organization_id)}
    assert _error(http(ADMIN, path, unknown, method=edit.method))[0] == 400


def test_nothing_is_created_for_another_organization(
    http: Http, session_factory: Factory, org_b: World
) -> None:
    theirs = _paths(org_b)
    for name in ("technician time off", "contact"):
        create = CREATES[name]
        response = http(ADMIN, create.path.format(**theirs), create.body(http.world))
        assert _error(response) == (404, "NOT_FOUND"), name
    asset = CREATES["asset"]
    ours = asset.body(http.world)
    their_customer = http(ADMIN, asset.path, ours | {"customer_account_id": theirs["customer"]})
    assert _error(their_customer)[0] == 404
    their_type = http(ADMIN, asset.path, ours | {"asset_type_id": theirs["asset_type"]})
    assert _wrong_fields(their_type) == {"asset_type_id"}
    assert _rows(session_factory, org_b, Asset) == 1


def test_a_code_that_is_taken_names_its_field(http: Http) -> None:
    taken = [
        ("/admin/skills", {"code": "PUMPS", "name": "Other"}, "code"),
        ("/admin/regions", {"code": "north", "name": "Other"}, "code"),
        ("/admin/asset-types", {"code": "PUMP", "name": "Other"}, "code"),
        ("/admin/customers", {"account_ref": "ACC-1", "name": "Other"}, "account_ref"),
        (
            "/admin/assets",
            CREATES["asset"].body(http.world) | {"external_ref": "PUMP-1"},
            "external_ref",
        ),
        (
            "/admin/technicians",
            {"employee_ref": "T-1", "name": "Other", "email": "other@example.test"},
            "employee_ref",
        ),
    ]
    for path, body, field in taken:
        response = http(ADMIN, path, body)
        assert _error(response) == (409, "CODE_IN_USE"), path
        (problem,) = response.json()["error"]["details"]["fields"]
        assert problem["field"] == field


def test_a_contact_is_not_added_twice(http: Http) -> None:
    path = CREATES["contact"].path.format(**_paths(http.world))
    body = CREATES["contact"].body(http.world)
    http(ADMIN, path, body)

    assert _error(http(ADMIN, path, body)) == (409, "DUPLICATE_RESOURCE")


def test_a_technician_with_open_jobs_is_not_switched_off(
    http: Http, session_factory: Factory
) -> None:
    path = f"/admin/technicians/{http.world.ids[TechnicianProfile]}"
    with session_factory.begin() as session:
        session.execute(
            update(TechnicianAssignment)
            .where(TechnicianAssignment.organization_id == http.world.organization_id)
            .values(status=AssignmentStatus.APPROVED)
        )

    refused = http(ADMIN, path, {"status": "inactive", "expected_version": 1}, method="PATCH")

    assert _error(refused) == (409, "TECHNICIAN_HAS_OPEN_ASSIGNMENTS")
    assert refused.json()["error"]["details"]["work_orders"] == ["WO-1"]
    details = http(ADMIN, path).json()
    assert (details["status"], details["open_work_orders"]) == ("active", ["WO-1"])


def test_the_reason_is_saved_and_warnings_are_shown(http: Http, session_factory: Factory) -> None:
    technician = http.world.ids[TechnicianProfile]
    body = {"status": "inactive", "reason": "Retired", "name": "New name", "expected_version": 1}

    saved = http(ADMIN, f"/admin/technicians/{technician}", body, method="PATCH").json()

    # The person has signed in, so the name is theirs.
    assert (saved["change"], saved["warnings"]) == ("updated", ["person_details_kept"])
    with session_factory() as session:
        (event,) = session.scalars(
            select(AuditEvent).where(AuditEvent.resource_id == technician)
        ).all()
    assert event.action == "technician.deactivated"
    assert typed_reason(session_factory, event) == "Retired"
    assert (event.source, event.actor_id) == ("api", http.world.admin_id)


# --- Every read ---------------------------------------------------------------------------

LISTS = {
    "/admin/skills": "PUMPS",
    "/admin/regions": "NORTH",
    "/admin/asset-types": "PUMP",
    "/admin/technicians": "T-1",
    "/admin/technicians/availability": "T-1",
    "/admin/customers": "ACC-1",
    "/admin/assets": "PUMP-1",
}
OTHER_READS = [
    "/admin/technicians/{technician}",
    "/admin/technicians/{technician}/time-off",
    "/admin/customers/{customer}",
    "/admin/customers/{customer}/contacts",
    "/admin/assets/{asset}",
]


@pytest.mark.parametrize("path", [*LISTS, *OTHER_READS, "/admin/setup/status"])
def test_only_admins_read_setup_data(http: Http, path: str) -> None:
    path = path.format(**_paths(http.world))

    assert http(ADMIN, path).status_code == 200
    for role in (Role.TECHNICIAN, Role.CUSTOMER):
        assert _error(http(role, path)) == (403, "PERMISSION_DENIED")


@pytest.mark.parametrize("path", OTHER_READS)
def test_another_organizations_records_are_not_found(http: Http, org_b: World, path: str) -> None:
    assert _error(http(ADMIN, path.format(**_paths(org_b)))) == (404, "NOT_FOUND")
    missing = dict.fromkeys(_paths(org_b), str(uuid4()))
    assert _error(http(ADMIN, path.format(**missing))) == (404, "NOT_FOUND")


@pytest.mark.parametrize("path", LISTS)
def test_lists_show_only_the_own_organization_and_find_text(
    http: Http, org_b: World, path: str
) -> None:
    (row,) = http(ADMIN, path).json()["items"]
    own = {str(value) for value in http.world.ids.values()}
    assert row.get("id", row.get("technician_id")) in own

    assert len(http(ADMIN, f"{path}?q={LISTS[path].lower()}").json()["items"]) == 1
    assert len(http(ADMIN, f"{path}?q=%20").json()["items"]) == 1
    # A percent sign is only a character, not "anything".
    assert http(ADMIN, f"{path}?q=%25").json()["items"] == []
    assert _wrong_fields(http(ADMIN, f"{path}?limit=0")) == {"query.limit"}


def _all_pages(http: Http, path: str, name: str) -> list[str]:
    found: list[str] = []
    cursor = ""
    for _ in range(10):
        page = http(ADMIN, f"{path}?limit=2{cursor}").json()
        assert len(page["items"]) <= 2
        found += [item[name] for item in page["items"]]
        if page["next_cursor"] is None:
            return found
        cursor = f"&cursor={page['next_cursor']}"
    raise AssertionError("the pages never end")


def test_pages_follow_the_order_and_miss_nothing(http: Http) -> None:
    world = http.world
    for number in (4, 2, 3, 1):
        email = f"p{number}-{world.organization_id}@example.test"
        http(ADMIN, "/admin/skills", {"code": f"S{number}", "name": "Same"})
        # The same name twice: the order must still be clear.
        name = "adam" if number < 3 else "Zoe"
        http(
            ADMIN,
            "/admin/technicians",
            {"employee_ref": f"E{number}", "name": name, "email": email},
        )
        http(ADMIN, "/admin/customers", {"account_ref": f"C{number}", "name": name})
        http(
            ADMIN,
            "/admin/assets",
            CREATES["asset"].body(world) | ({"external_ref": f"a{number}"} if number > 1 else {}),
        )
        contacts = f"/admin/customers/{world.ids[CustomerAccount]}/contacts"
        http(ADMIN, contacts, {"name": name, "email": email})
        absence = {"starts_at": _in(number), "ends_at": _in(number + 1), "kind": "leave"}
        http(Role.TECHNICIAN, "/technician/time-off", absence)

    assert _all_pages(http, "/admin/skills", "code") == ["PUMPS", "S1", "S2", "S3", "S4"]
    technicians = _all_pages(http, "/admin/technicians", "name")
    assert technicians == ["adam", "adam", "Technician", "Zoe", "Zoe"]
    assert _all_pages(http, "/admin/technicians/availability", "name") == technicians
    assert len(set(_all_pages(http, "/admin/technicians", "id"))) == 5
    assert _all_pages(http, "/admin/customers", "name") == ["Acme", "adam", "adam", "Zoe", "Zoe"]
    # Without a reference first.
    assert _all_pages(http, "/admin/assets", "external_ref") == [None, "a2", "a3", "a4", "PUMP-1"]
    assert _all_pages(http, contacts, "name") == ["adam", "adam", "Customer", "Zoe", "Zoe"]
    time_off = f"/admin/technicians/{world.ids[TechnicianProfile]}/time-off"
    starts = _all_pages(http, time_off, "starts_at")
    assert len(starts) == 5
    assert starts == sorted(starts, reverse=True)


def test_the_filters_of_technicians(http: Http, session_factory: Factory) -> None:
    ids = _paths(http.world)
    added = invite(session_factory, http.world, Role.TECHNICIAN, expires_in=timedelta(seconds=-1))

    def names(query: str) -> list[str]:
        items = http(ADMIN, f"/admin/technicians?{query}").json()["items"]
        return [item["name"] for item in items]

    both, old, new = ["New Person", "Technician"], ["Technician"], ["New Person"]
    for query, expected in {
        "status=active": both,
        "status=inactive": [],
        f"skill={ids['skill']}": old,
        f"region={ids['region']}": old,
        "invitation_status=accepted": old,
        "invitation_status=expired": new,
        "invitation_status=sent": [],
        "warning=no_skills": new,
        "warning=no_work_hours": new,
        "warning=no_regions": new,
        "warning=skill_expiring": [],
        f"q={added.email}": new,
        f"q=person&skill={ids['skill']}": [],
    }.items():
        assert names(query) == expected, query
    assert _wrong_fields(http(ADMIN, "/admin/technicians?status=gone")) == {"query.status"}


def test_the_filters_of_customers_and_assets(http: Http) -> None:
    ids = _paths(http.world)
    empty = http(ADMIN, "/admin/customers", {"account_ref": "C-9", "name": "Empty"}).json()["id"]

    def found(path: str) -> list[str]:
        return [item["id"] for item in http(ADMIN, path).json()["items"]]

    for query, expected in {
        "missing=no_contacts": [empty],
        "missing=no_assets": [empty],
        "status=active": [ids["customer"], empty],
        "status=inactive": [],
    }.items():
        assert found(f"/admin/customers?{query}") == expected, query
    for query, expected in {
        f"customer_id={ids['customer']}": [ids["asset"]],
        f"customer_id={empty}": [],
        f"asset_type_id={ids['asset_type']}": [ids["asset"]],
        f"region_id={ids['region']}": [ids["asset"]],
        "status=retired": [],
        "q=acme": [ids["asset"]],
    }.items():
        assert found(f"/admin/assets?{query}") == expected, query
    assert found("/admin/skills?active=false") == []
    assert found("/admin/skills?active=true") == [ids["skill"]]


def test_the_details_of_a_technician(http: Http) -> None:
    ids = _paths(http.world)

    details = http(ADMIN, f"/admin/technicians/{ids['technician']}").json()

    assert details["skills"] == [
        {
            "id": ids["skill"],
            "code": "PUMPS",
            "name": "Pumps",
            "proficiency": "qualified",
            "valid_until": None,
        }
    ]
    assert details["regions"] == [{"id": ids["region"], "code": "NORTH", "name": "North"}]
    assert len(details["work_hours"]) == 7
    assert details["work_hours"][0] == {
        "weekday": 1,
        "start_time": "00:00:00",
        "end_time": "00:00:00",
    }
    assert (details["time_zone"], details["effective_time_zone"]) == (None, "UTC")
    assert (details["skill_count"], details["region_count"], details["warnings"]) == (1, 1, [])
    assert details["can_edit_person"] is False

    body = CREATES["technician"].body(http.world)
    added = http(ADMIN, "/admin/technicians", body).json()["id"]
    details = http(ADMIN, f"/admin/technicians/{added}").json()
    assert (details["can_edit_person"], details["invitation_status"]) == (True, "not_invited")
    assert details["effective_time_zone"] == "Asia/Karachi"


def test_the_latest_invitation_counts(http: Http, session_factory: Factory) -> None:
    added = invite(session_factory, http.world, Role.CUSTOMER, status=InvitationStatus.FAILED)
    contacts = f"/admin/customers/{http.world.ids[CustomerAccount]}/contacts"

    def states() -> dict[str, tuple[str, str, bool]]:
        items = http(ADMIN, contacts).json()["items"]
        return {
            item["user_id"]: (item["status"], item["invitation_status"], item["can_change_status"])
            for item in items
        }

    assert states() == {
        str(http.world.customer_id): ("active", "accepted", True),
        str(added.user_id): ("invited", "failed", False),
    }
    with session_factory.begin() as session:
        first = session.get_one(UserInvitation, added.invitation_id)
        session.add(
            UserInvitation(
                organization_id=first.organization_id,
                email=first.email,
                role=first.role,
                customer_account_id=first.customer_account_id,
                user_id=first.user_id,
                status=InvitationStatus.SENT,
                sent_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    assert states()[str(added.user_id)] == ("invited", "sent", False)


# --- Time off and availability ------------------------------------------------------------


def test_time_off_is_listed_and_cancelled(http: Http) -> None:
    technician = http.world.ids[TechnicianProfile]
    path = f"/admin/technicians/{technician}/time-off"
    added = http(Role.TECHNICIAN, "/technician/time-off", _time_off(http.world)).json()["id"]

    page = http(ADMIN, path).json()
    assert page["time_zone"] == "UTC"
    new, old = page["items"]
    assert (new["id"], new["note"], new["source"]) == (added, "Family", "technician")
    assert (new["can_cancel"], old["can_cancel"]) == (True, False)
    assert http(Role.TECHNICIAN, "/technician/time-off").json() == page

    for _ in range(2):
        assert http(ADMIN, f"{path}/{added}", method="DELETE").status_code == 204
    new, old = http(ADMIN, path).json()["items"]
    assert new["cancelled_at"] is not None
    assert new["can_cancel"] is False
    over = http(ADMIN, f"{path}/{old['id']}", method="DELETE")
    assert _error(over) == (409, "INVALID_STATE_TRANSITION")


def test_who_may_cancel_time_off(http: Http, org_b: World) -> None:
    world = http.world
    add = f"/admin/technicians/{world.ids[TechnicianProfile]}/time-off"
    own = http(ADMIN, add, _time_off(world)).json()["id"]
    other = http(ADMIN, "/admin/technicians", CREATES["technician"].body(world)).json()["id"]
    theirs = http(ADMIN, f"/admin/technicians/{other}/time-off", _time_off(world)).json()["id"]
    foreign = org_b.ids[TechnicianTimeOff]

    def cancel(role: Role, path: str) -> Any:
        return http(role, path, method="DELETE")

    assert _error(cancel(Role.TECHNICIAN, f"{add}/{own}"))[0] == 403
    for role in (ADMIN, Role.CUSTOMER):
        assert _error(cancel(role, f"/technician/time-off/{own}"))[0] == 403
        assert _error(http(role, "/technician/time-off"))[0] == 403
    for time_off in (theirs, foreign):
        assert _error(cancel(Role.TECHNICIAN, f"/technician/time-off/{time_off}"))[0] == 404
        assert _error(cancel(ADMIN, f"{add}/{time_off}"))[0] == 404
    # Entered by the admin, but it is still the technician's own.
    assert cancel(Role.TECHNICIAN, f"/technician/time-off/{own}").status_code == 204


def test_times_without_a_time_zone_are_refused(http: Http) -> None:
    body = _time_off(http.world) | {"starts_at": "2030-01-01T08:00:00"}
    assert _wrong_fields(http(Role.TECHNICIAN, "/technician/time-off", body)) == {"starts_at"}


def test_who_is_available_now(http: Http) -> None:
    def now() -> Body:
        (item,) = http(ADMIN, "/admin/technicians/availability").json()["items"]
        assert isinstance(item, dict)
        return item

    working = now()
    assert (working["on_shift_now"], working["time_off_now"]) == (True, False)
    assert (working["open_jobs"], working["max_active_jobs"]) == (0, None)
    assert working["next_available_start"] is not None

    away = _time_off(http.world) | {"starts_at": _in(-1)}
    http(Role.TECHNICIAN, "/technician/time-off", away)
    absent = now()
    assert (absent["on_shift_now"], absent["time_off_now"]) == (False, True)
    back = datetime.fromisoformat(absent["next_available_start"])
    assert back == datetime.fromisoformat(_END)


# --- Setup status -------------------------------------------------------------------------


def _issues(http: Http) -> tuple[bool, dict[str, int]]:
    status = http(ADMIN, "/admin/setup/status").json()
    return status["ready_for_assignments"], {i["code"]: i["count"] for i in status["issues"]}


def test_the_setup_status_counts_what_is_missing(http: Http, session_factory: Factory) -> None:
    world, ids = http.world, _paths(http.world)
    status = http(ADMIN, "/admin/setup/status").json()
    assert status["counts"] == dict.fromkeys(status["counts"], 1)
    assert _issues(http) == (True, {"NO_DEFAULT_CAPACITY": 1})

    http(ADMIN, "/admin/technicians", CREATES["technician"].body(world))
    http(ADMIN, "/admin/customers", CREATES["customer"].body(world))
    http(ADMIN, "/admin/asset-types", CREATES["asset type"].body(world))
    invite(session_factory, world, Role.CUSTOMER, status=InvitationStatus.FAILED)
    invite(session_factory, world, Role.TECHNICIAN, expires_in=timedelta(seconds=-1))
    skill = {"skill_id": ids["skill"], "proficiency": "expert", "valid_until": _in(5)[:10]}
    path = f"/admin/technicians/{ids['technician']}/skills"
    http(ADMIN, path, {"skills": [skill], "expected_version": 1}, method="PUT")

    assert _issues(http) == (
        True,
        {
            "ASSET_TYPE_NO_SKILLS": 1,
            "TECHNICIAN_NO_SKILLS": 2,
            "TECHNICIAN_NO_WORK_HOURS": 2,
            "TECHNICIAN_NO_REGIONS": 2,
            "TECHNICIAN_SKILL_EXPIRING": 1,
            "NO_DEFAULT_CAPACITY": 3,
            "CUSTOMER_NO_CONTACTS": 1,
            "CUSTOMER_NO_ASSETS": 1,
            "INVITES_NOT_SENT": 1,
            "INVITATION_FAILED": 1,
            "INVITATION_EXPIRED": 1,
        },
    )


def test_the_setup_status_is_not_ready_without_a_fitting_technician(http: Http) -> None:
    ids = _paths(http.world)
    body = {"work_hours": [], "expected_version": 1}
    http(ADMIN, f"/admin/technicians/{ids['technician']}/work-hours", body, method="PUT")

    ready, issues = _issues(http)

    assert ready is False
    assert issues["NO_TECHNICIAN_READY"] == 1


# --- Required skills of a job -------------------------------------------------------------


def test_the_backend_says_when_required_skills_can_be_edited(
    http: Http, session_factory: Factory
) -> None:
    job = http.world.ids[WorkOrder]

    def actions() -> list[str]:
        found = http(ADMIN, f"/work-orders/{job}").json()["allowed_actions"]
        assert isinstance(found, list)
        return found

    assert actions() == ["edit_required_skills"]
    with session_factory.begin() as session:
        session.get_one(WorkOrder, job).status = WorkOrderStatus.IN_PROGRESS
    assert "edit_required_skills" not in actions()
