"""What the screens of Phase 4 call (Doc 09 §25.1, §26.8, §27), over HTTP."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.errors import ErrorResponse
from app.application.complaints.update import ComplaintCorrection, UpdateComplaint
from app.application.evidence.upload import FileUpload, UploadComplaintFile
from app.application.reviews.complaint_decisions import RejectComplaint
from app.application.work_orders.skills import SetWorkOrderRequiredSkills
from app.common.exceptions import AppError
from app.domain.assets.enums import AssetStatus
from app.domain.complaints.enums import (
    CancelReason,
    ComplaintStatus,
    Priority,
    RelationKind,
    Severity,
)
from app.domain.organizations.enums import (
    CustomerAccountStatus,
    MembershipStatus,
    Role,
    UserStatus,
)
from app.domain.work_orders.enums import CompletionOutcome
from app.infrastructure.database.models import (
    Asset,
    Complaint,
    CustomerAccount,
    CustomerAccountMember,
    OrganizationMember,
    User,
)
from app.infrastructure.storage.local import LocalFileStorage
from tests.images import photo
from tests.integration.signin import error_code
from tests.integration.test_closing import Closing
from tests.integration.test_intake import Http, key, make_intake
from tests.integration.test_work import INCOMPLETE, NOT_FIXED
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus


@pytest.fixture
def closing(session_factory: Factory, org_a: World) -> Closing:
    return Closing(make_intake(session_factory, org_a))


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def _second_customer(session_factory: Factory, world: World) -> tuple[str, UUID]:
    """Somebody of another customer account in the same organization: (Clerk ID, account)."""
    with session_factory.begin() as session:
        user = User(
            email=f"other-{uuid4().hex}@example.test",
            display_name="Other",
            clerk_user_id=f"user_{uuid4().hex}",
            status=UserStatus.ACTIVE,
        )
        own = {"organization_id": world.organization_id}
        account = CustomerAccount(**own, name="Globex", account_ref=f"C-{uuid4().hex[:8]}")
        session.add_all([user, account])
        session.flush()
        session.add(
            CustomerAccountMember(
                **own,
                customer_account_id=account.id,
                user_id=user.id,
                status=MembershipStatus.ACTIVE,
            )
        )
        assert user.clerk_user_id is not None
        return user.clerk_user_id, account.id


def _as(http: Http, role: Role, clerk_user_id: str) -> Http:
    """The same app, but another person signs in for this role."""
    return Http(http.app, replace(http.world, clerk={**http.world.clerk, role: clerk_user_id}))


def _error(response: Any) -> tuple[int, str]:
    """Also checks that the OpenAPI document describes this error."""
    ErrorResponse.model_validate(response.json())
    return error_code(response)


def _wrong_fields(response: Any) -> set[str]:
    assert _error(response)[0] == 422, response.json()
    return {field["field"] for field in response.json()["error"]["details"]["fields"]}


# --- The changes --------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    path: str
    start: ComplaintStatus
    body: dict[str, Any]
    role: Role = Role.CUSTOMER
    success: int = 200
    after: dict[str, Any] | None = None
    needs_version: bool = True
    # Where a blank text is refused, and what is sent too much.
    text_field: str = "reason"


NOTE = Change(
    "/complaints/{id}/notes",
    C.PENDING_ADMIN_REVIEW,
    {"body": "It hums."},
    success=201,
    after={"body": "It hums.", "author_name": "Customer"},
    needs_version=False,
    text_field="body",
)
CANCEL = Change(
    "/complaints/{id}/cancel",
    C.PENDING_ADMIN_REVIEW,
    {"reason_text": "We bought a new one."},
    after={"result": "cancelled", "status": "cancelled", "review_id": None},
    text_field="reason_text",
)
FIXED = Change(
    "/complaints/{id}/resolution",
    C.AWAITING_CUSTOMER_CONFIRMATION,
    {"outcome": "fixed"},
    after={"status": "completed", "review_id": None},
    text_field="outcome",
)
REOPEN = Change(
    "/complaints/{id}/reopen",
    C.COMPLETED,
    {"reason": "It leaks again."},
    after={"status": "pending_admin_review"},
)
ADMIN_CANCEL = Change(
    "/admin/complaints/{id}/cancel",
    C.IN_PROGRESS,
    {"reason_code": "admin_decision", "reason_text": "The building is closed."},
    role=Role.ADMIN,
    after={"result": "cancelled", "status": "cancelled", "review_id": None},
    text_field="reason_text",
)
CHANGES = [NOTE, CANCEL, FIXED, REOPEN, ADMIN_CANCEL]
IDS = ["note", "cancel", "resolution", "reopen", "admin-cancel"]
every_change = pytest.mark.parametrize("change", CHANGES, ids=IDS)


def _prepare(closing: Closing, change: Change) -> tuple[UUID, str, dict[str, Any]]:
    complaint_id = closing.at(change.start)
    version = closing.intake.row(complaint_id).version
    body = change.body | ({"expected_version": version} if change.needs_version else {})
    return complaint_id, change.path.format(id=complaint_id), body


@every_change
def test_a_change_works_and_a_retry_does_nothing_more(
    http: Http, closing: Closing, change: Change
) -> None:
    complaint_id, path, body = _prepare(closing, change)
    same = key()

    first = http(change.role, path, body, key=same)
    counts = closing.intake.counts()
    again = http(change.role, path, body, key=same)

    assert first.status_code == change.success, first.json()
    assert first.json().items() >= (change.after or {}).items()
    assert (again.status_code, again.json()) == (first.status_code, first.json())
    assert closing.intake.counts() == counts
    if "status" in first.json():
        assert closing.complaint_status(complaint_id) == first.json()["status"]
    other = body | {change.text_field: "not_fixed" if change is FIXED else "Something else."}
    assert _error(http(change.role, path, other, key=same)) == (409, "IDEMPOTENCY_KEY_REUSED")


@every_change
def test_a_change_is_refused_to_everyone_else(
    http: Http, closing: Closing, org_b: World, change: Change
) -> None:
    complaint_id, path, body = _prepare(closing, change)
    counts = closing.intake.counts()

    for role in set(Role) - {change.role}:
        assert _error(http(role, path, body)) == (403, "PERMISSION_DENIED"), role
    elsewhere = Http(http.app, org_b)
    assert _error(elsewhere(change.role, path, body)) == (404, "NOT_FOUND")
    if change.role is Role.CUSTOMER:
        stranger, _ = _second_customer(closing.session_factory, closing.world)
        other_account = _as(http, Role.CUSTOMER, stranger)
        assert _error(other_account(change.role, path, body)) == (404, "NOT_FOUND")

    assert closing.intake.counts() == counts
    assert closing.complaint_status(complaint_id) is change.start


@every_change
def test_a_change_needs_a_key_and_valid_input(http: Http, closing: Closing, change: Change) -> None:
    complaint_id, path, body = _prepare(closing, change)
    counts = closing.intake.counts()

    def send(json: dict[str, Any], **options: Any) -> Any:
        return http(change.role, path, json, **options)

    assert _wrong_fields(send(body, headers={})) == {"header.Idempotency-Key"}
    assert _wrong_fields(send(body, key="short")) == {"header.Idempotency-Key"}
    assert _wrong_fields(send(body | {change.text_field: "  "})) == {change.text_field}
    for extra in ("organization_id", "status"):
        assert _error(send(body | {extra: str(uuid4())})) == (400, "INVALID_REQUEST")
    if change.needs_version:
        without = {name: value for name, value in body.items() if name != "expected_version"}
        assert _wrong_fields(send(without)) == {"expected_version"}
        old = send(body | {"expected_version": body["expected_version"] + 1})
        assert _error(old) == (409, "STALE_VERSION")
        assert old.json()["error"]["details"]["current_version"] == body["expected_version"]
    if change in (NOTE, FIXED, REOPEN):
        assert _wrong_fields(send(body | {"evidence_ids": [str(uuid4())]})) == {"evidence_ids"}

    assert closing.intake.counts() == counts
    assert closing.complaint_status(complaint_id) is change.start


def test_cancel_becomes_a_request_once_work_has_started(http: Http, closing: Closing) -> None:
    complaint_id = closing.at(C.ASSIGNED)
    path = f"/complaints/{complaint_id}"
    seen = http(Role.CUSTOMER, path).json()
    assert "cancel" in seen["allowed_actions"]
    closing.start(complaint_id)  # While the customer is still reading.

    body = {"reason_text": "Too slow.", "expected_version": seen["version"]}
    asked = http(Role.CUSTOMER, f"{path}/cancel", body)

    assert asked.status_code == 200
    assert asked.json()["result"] == "cancellation_requested"
    assert asked.json()["status"] == "in_progress"
    twice = http(Role.CUSTOMER, f"{path}/cancel", body)
    assert _error(twice) == (409, "CANCELLATION_ALREADY_REQUESTED")
    assert twice.json()["error"]["details"]["review_id"] == asked.json()["review_id"]
    links = http(Role.ADMIN, path).json()["pending_reviews"]
    assert links == [{"review_id": asked.json()["review_id"], "type": "cancellation_request"}]
    assert http(Role.CUSTOMER, path).json()["pending_reviews"] == []


def test_not_fixed_needs_a_comment_and_opens_a_review(http: Http, closing: Closing) -> None:
    complaint_id = closing.at(C.AWAITING_CUSTOMER_CONFIRMATION)
    path = f"/complaints/{complaint_id}"
    details = http(Role.CUSTOMER, path).json()
    assert details["confirmation_due_at"] is not None
    body = {"outcome": "not_fixed", "expected_version": details["version"]}

    for comment in (None, "  "):
        missing = http(Role.CUSTOMER, f"{path}/resolution", body | {"comment": comment})
        assert _error(missing) == (422, "MISSING_FIELDS")
        assert _wrong_fields(missing) == {"comment"}
    answered = http(Role.CUSTOMER, f"{path}/resolution", body | {"comment": "It leaks."}).json()

    assert answered["status"] == "pending_admin_review"
    review = http(Role.ADMIN, f"/reviews/{answered['review_id']}").json()
    assert (review["kind"], review["reason"]) == ("reopen", "It leaks.")


def test_too_late_to_reopen_but_not_to_report_again(http: Http, closing: Closing) -> None:
    complaint_id = closing.at(C.COMPLETED)
    completed_at = closing.intake.row(complaint_id).completed_at
    assert completed_at is not None
    closing.intake.set(complaint_id, completed_at=completed_at.replace(year=2020))
    details = http(Role.CUSTOMER, f"/complaints/{complaint_id}").json()
    assert details["allowed_actions"] == ["report_again"]

    late = http(
        Role.CUSTOMER,
        f"/complaints/{complaint_id}/reopen",
        {"reason": "Again.", "expected_version": details["version"]},
    )
    assert _error(late) == (409, "REOPEN_WINDOW_CLOSED")
    assert late.json()["error"]["details"]["hint"] == "follow_up"
    created = http(
        Role.CUSTOMER,
        "/complaints",
        {"description": "Again.", "follow_up_of_complaint_id": str(complaint_id)},
    )
    follow_up = http(Role.CUSTOMER, f"/complaints/{created.json()['complaint_id']}").json()
    assert follow_up["related"]["follow_up_of"]["complaint_id"] == str(complaint_id)


def test_a_follow_up_of_a_complaint_that_an_admin_closed(
    http: Http, closing: Closing, org_b: World
) -> None:
    complaint_id = closing.at(C.AWAITING_CUSTOMER_CONFIRMATION)
    closing.confirm(complaint_id, CompletionOutcome.NOT_FIXED, comment="It leaks again.")
    closing.intake.decide(RejectComplaint, complaint_id, "That is the rain.")
    report = {"description": "Again.", "asset_id": str(closing.intake.asset_id)}
    body = report | {"follow_up_of_complaint_id": str(complaint_id)}
    counts = closing.intake.counts()

    assert _error(http(Role.CUSTOMER, "/complaints", report)) == (409, "POSSIBLE_DUPLICATE")
    for role in (Role.ADMIN, Role.TECHNICIAN):
        assert _error(http(role, "/complaints", body)) == (403, "PERMISSION_DENIED")
    stranger, _ = _second_customer(closing.session_factory, closing.world)
    for other in (Http(http.app, org_b), _as(http, Role.CUSTOMER, stranger)):
        assert _error(other(Role.CUSTOMER, "/complaints", body)) == (404, "NOT_FOUND")
        without_asset = {"description": "Again.", "follow_up_of_complaint_id": str(complaint_id)}
        assert _error(other(Role.CUSTOMER, "/complaints", without_asset)) == (404, "NOT_FOUND")
    assert _wrong_fields(http(Role.CUSTOMER, "/complaints", body, headers={})) == {
        "header.Idempotency-Key"
    }
    wrong = body | {"follow_up_of_complaint_id": "FO-1"}
    assert _wrong_fields(http(Role.CUSTOMER, "/complaints", wrong)) == {"follow_up_of_complaint_id"}
    assert closing.intake.counts() == counts

    same = key()
    created = http(Role.CUSTOMER, "/complaints", body, key=same)
    again = http(Role.CUSTOMER, "/complaints", body, key=same)

    assert created.status_code == 201, created.json()
    assert again.json() == created.json()
    other_text = body | {"description": "Something else."}
    assert _error(http(Role.CUSTOMER, "/complaints", other_text, key=same)) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    details = http(Role.CUSTOMER, f"/complaints/{created.json()['complaint_id']}").json()
    assert details["related"]["follow_up_of"]["complaint_id"] == str(complaint_id)


# --- Marking a duplicate ------------------------------------------------------------------


def test_an_admin_marks_a_duplicate(http: Http, closing: Closing) -> None:
    original, complaint_id = closing.at(C.APPROVED), closing.at(C.PENDING_ADMIN_REVIEW)
    cancelled = closing.at(C.CANCELLED)
    _, foreign_account = _second_customer(closing.session_factory, closing.world)
    foreign = closing.at(C.PENDING_ADMIN_REVIEW)
    closing.intake.set(foreign, customer_account_id=foreign_account, asset_id=None)
    admin = f"/admin/complaints/{complaint_id}"

    listed = http(Role.ADMIN, f"{admin}/possible-originals").json()["items"]
    offered = {UUID(row["complaint_id"]) for row in listed}
    assert original in offered
    assert not offered & {complaint_id, cancelled, foreign}
    reference = closing.intake.row(original).reference
    found = http(Role.ADMIN, f"{admin}/possible-originals?q={reference}").json()["items"]
    assert str(original) in {row["complaint_id"] for row in found}

    version = closing.intake.row(complaint_id).version
    body = {"reason_code": "duplicate", "expected_version": version}
    for wrong in (complaint_id, cancelled, foreign):
        refused = http(
            Role.ADMIN, f"{admin}/cancel", body | {"duplicate_of_complaint_id": str(wrong)}
        )
        assert _wrong_fields(refused) == {"duplicate_of_complaint_id"}
    marked = http(
        Role.ADMIN, f"{admin}/cancel", body | {"duplicate_of_complaint_id": str(original)}
    )

    assert marked.json()["result"] == "cancelled"
    row = closing.intake.row(complaint_id)
    assert (row.cancel_reason_code, row.relation_kind, row.related_complaint_id) == (
        CancelReason.DUPLICATE,
        RelationKind.DUPLICATE_OF,
        original,
    )


def test_only_an_admin_of_the_organization_sees_possible_originals(
    http: Http, closing: Closing, org_b: World
) -> None:
    path = f"/admin/complaints/{closing.at(C.PENDING_ADMIN_REVIEW)}/possible-originals"

    for role in (Role.CUSTOMER, Role.TECHNICIAN):
        assert _error(http(role, path)) == (403, "PERMISSION_DENIED")
    assert _error(Http(http.app, org_b)(Role.ADMIN, path)) == (404, "NOT_FOUND")
    assert _wrong_fields(http(Role.ADMIN, f"{path}?limit=0")) == {"query.limit"}


@pytest.mark.parametrize(
    "wrong",
    [
        {"reason_code": "duplicate"},
        {"reason_code": "admin_decision"},
        {
            "reason_code": "admin_decision",
            "reason_text": "x",
            "duplicate_of_complaint_id": str(uuid4()),
        },
        {"reason_code": "customer_request", "reason_text": "x"},
    ],
)
def test_the_reason_of_an_admin_must_fit(
    http: Http, closing: Closing, wrong: dict[str, Any]
) -> None:
    path = f"/admin/complaints/{closing.world.ids[Complaint]}/cancel"

    assert _error(http(Role.ADMIN, path, wrong | {"expected_version": 1})) == (
        422,
        "VALIDATION_FAILED",
    )


# --- The lists ----------------------------------------------------------------------------


def test_similar_complaints(http: Http, closing: Closing, org_b: World) -> None:
    complaint_id = closing.intake.create().complaint_id
    path = f"/complaints/similar?asset_id={closing.intake.asset_id}"

    (similar,) = http(Role.CUSTOMER, path).json()["items"]
    assert similar["complaint_id"] == str(complaint_id)
    assert (similar["match_reason"], similar["allowed_actions"]) == (
        "open_same_asset",
        ["add_note"],
    )
    assert http(Role.CUSTOMER, "/complaints/similar").json() == {"items": []}
    assert _wrong_fields(http(Role.CUSTOMER, "/complaints/similar?asset_id=x")) == {
        "query.asset_id"
    }
    # The same candidates, and the same shape, when the complaint is sent.
    body = {"description": "It leaks.", "asset_id": str(closing.intake.asset_id)}
    refused = http(Role.CUSTOMER, "/complaints", body)
    assert _error(refused) == (409, "POSSIBLE_DUPLICATE")
    (candidate,) = refused.json()["error"]["details"]["candidates"]
    assert candidate.keys() == similar.keys()
    assert candidate["complaint_id"] == similar["complaint_id"]

    for role in (Role.ADMIN, Role.TECHNICIAN):
        assert _error(http(role, path)) == (403, "PERMISSION_DENIED")
    stranger, _ = _second_customer(closing.session_factory, closing.world)
    for other in (Http(http.app, org_b), _as(http, Role.CUSTOMER, stranger)):
        assert _error(other(Role.CUSTOMER, path)) == (404, "NOT_FOUND")


def test_a_customer_lists_their_own_equipment(http: Http, closing: Closing, org_b: World) -> None:
    factory, world = closing.session_factory, closing.world
    mine = {str(closing.intake.asset_id), str(world.ids[Asset])}

    def ids(path: str = "", who: Http = http) -> list[str]:
        page = who(Role.CUSTOMER, f"/me/assets{path}").json()
        return [asset["id"] for asset in page["items"]]

    first = http(Role.CUSTOMER, "/me/assets?limit=1").json()
    assert first["items"][0]["account_name"] == "Acme"
    second = ids(f"?limit=1&cursor={first['next_cursor']}")
    assert {first["items"][0]["id"], *second} == mine == set(ids())
    with factory() as session:
        reference = session.get_one(Asset, closing.intake.asset_id).external_ref
    assert ids(f"?q={reference}") == [str(closing.intake.asset_id)]
    assert ids("?q=%25") == []  # A percent sign is only text.

    stranger, _ = _second_customer(factory, world)
    assert ids(who=_as(http, Role.CUSTOMER, stranger)) == []
    assert not mine & set(ids(who=Http(http.app, org_b)))
    for role in (Role.ADMIN, Role.TECHNICIAN):
        assert _error(http(role, "/me/assets")) == (403, "PERMISSION_DENIED")

    with factory.begin() as session:
        session.get_one(Asset, closing.intake.asset_id).status = AssetStatus.RETIRED
    assert ids() == [str(world.ids[Asset])]
    with factory.begin() as session:
        account = session.get_one(CustomerAccount, world.ids[CustomerAccount])
        account.status = CustomerAccountStatus.INACTIVE
    assert ids() == []


def test_filters_of_the_complaint_list(http: Http, closing: Closing) -> None:
    waiting = closing.at(C.PENDING_ADMIN_REVIEW)
    rejected = closing.at(C.REJECTED)
    reference = closing.intake.row(waiting).reference
    closing.intake.set(waiting, priority=Priority.URGENT, description="100% wet")

    def ids(role: Role, query: str) -> set[UUID]:
        page = http(role, f"/complaints?limit=100&{query}").json()
        return {UUID(row["complaint_id"]) for row in page["items"]}

    for role in (Role.ADMIN, Role.CUSTOMER):
        assert waiting in ids(role, "state=open")
        assert rejected not in ids(role, "state=open")
        assert ids(role, "state=finished") == {rejected} == ids(role, "status=rejected")
        assert ids(role, "state=open&status=rejected") == set()
        assert ids(role, f"q={reference}&state=open") >= {waiting}
        assert ids(role, "q=100%25 WET") == {waiting}
        assert ids(role, "q=acme") >= {waiting, rejected}
        assert ids(role, "q=nobody") == set()
    assert ids(Role.ADMIN, "priority=urgent") == {waiting}
    # A customer does not see the priority, so a filter must not tell them.
    refused = http(Role.CUSTOMER, "/complaints?priority=urgent")
    assert _error(refused) == (403, "PERMISSION_DENIED")
    (row,) = http(Role.ADMIN, "/complaints?priority=urgent").json()["items"]
    assert row["account_name"] == "Acme"
    assert row["asset_type"]
    for wrong in ("state=closed", "priority=high%20", f"q={'x' * 101}"):
        assert _error(http(Role.ADMIN, f"/complaints?{wrong}"))[0] == 422


def test_a_person_who_is_also_an_admin_can_look_at_their_own(http: Http, closing: Closing) -> None:
    """As an admin they see everything. In the customer area, only what belongs to them."""
    factory, world = closing.session_factory, closing.world
    clerk_id, account_id = _second_customer(factory, world)
    with factory.begin() as session:
        user_id = session.query(User.id).filter_by(clerk_user_id=clerk_id).scalar()
        assert user_id is not None
        session.add(
            OrganizationMember(
                organization_id=world.organization_id,
                user_id=user_id,
                role=Role.ADMIN,
                status=MembershipStatus.ACTIVE,
            )
        )
    both = _as(http, Role.ADMIN, clerk_id)
    foreign, question = closing.intake.asked()
    own = closing.at(C.PENDING_ADMIN_REVIEW)
    closing.intake.set(own, customer_account_id=account_id, asset_id=None)

    def ids(path: str, name: str) -> set[str]:
        return {row[name] for row in both(Role.ADMIN, path).json()["items"]}

    assert ids("/complaints?limit=100", "complaint_id") >= {str(own), str(foreign)}
    assert ids("/complaints?mine=true", "complaint_id") == {str(own)}
    assert str(question) in ids("/information-requests?status=open&limit=100", "id")
    for role in ("customer", "technician"):
        assert ids(f"/information-requests?addressee={role}", "id") == set()
    nobody = both(Role.ADMIN, "/information-requests?addressee=admin")
    assert _wrong_fields(nobody) == {"query.addressee"}
    actions = both(Role.ADMIN, f"/complaints/{own}").json()["allowed_actions"]
    assert actions == [
        "add_note",
        "add_files",
        "cancel",
        "update",
        "cancel_as_admin",
        "mark_duplicate",
    ]
    assert both(Role.ADMIN, f"/complaints/{foreign}").json()["allowed_actions"] == actions[3:]


def test_the_numbers_of_the_overview(http: Http, closing: Closing, org_b: World) -> None:
    path = "/admin/operations/summary"
    before = http(Role.ADMIN, path).json()
    elsewhere = Http(http.app, org_b)(Role.ADMIN, path).json()
    closing.intake.create(confirm_not_duplicate=True, severity=Severity.SAFETY_RISK)
    closing.intake.decide(
        RejectComplaint,
        closing.intake.create(
            confirm_not_duplicate=True, severity=Severity.SAFETY_RISK
        ).complaint_id,
    )
    closing.at(C.PENDING_REPORT_REVIEW)

    after = http(Role.ADMIN, path).json()

    assert set(after["complaints"]) == set(C)
    assert after["pending_reviews"].keys() == before["pending_reviews"].keys()

    def more(*names: str) -> int:
        new, old = after, before
        for name in names:
            new, old = new[name], old[name]
        return int(new) - int(old)

    assert more("complaints", "rejected") == more("complaints", "pending_report_review") == 1
    assert more("pending_reviews", "complaint_review") == 1
    assert more("pending_reviews", "report_review") == 1
    assert (more("open_complaints"), more("open_safety_risks")) == (2, 1)
    assert Http(http.app, org_b)(Role.ADMIN, path).json() == elsewhere
    for role in (Role.CUSTOMER, Role.TECHNICIAN):
        assert _error(http(role, path)) == (403, "PERMISSION_DENIED")


# --- What is offered is what works --------------------------------------------------------


WORK_STEPS = {
    "start",
    "add_update",
    "submit_completion",
    "report_blocker",
    "release",
    "edit_required_skills",
}


def _steps(closing: Closing, folder: Path) -> dict[str, Callable[[UUID], object]]:
    other = closing.at(C.PENDING_ADMIN_REVIEW)
    upload = UploadComplaintFile(closing.uow, LocalFileStorage(folder))
    return {
        "add_note": closing.add_note,
        # The customer's side. A technician can add files only while the work is under way,
        # and then the complaint is open, so the customer can too.
        "add_files": lambda complaint_id: upload.execute(
            closing.customer,
            complaint_id,
            FileUpload(name="pump.jpg", content=photo()),
            idempotency_key=key(),
        ),
        "cancel": closing.cancel,
        "ask_to_cancel": closing.cancel,
        "confirm_resolution": closing.confirm,
        "reopen": closing.reopen,
        "update": lambda complaint_id: UpdateComplaint(closing.uow).execute(
            closing.admin,
            complaint_id,
            ComplaintCorrection(
                expected_version=closing.intake.row(complaint_id).version, priority=Priority.HIGH
            ),
        ),
        "cancel_as_admin": closing.admin_cancel,
        "mark_duplicate": lambda complaint_id: closing.duplicate(complaint_id, other),
        "start": closing.start,
        "add_update": closing.note,
        "submit_completion": closing.submit,
        "report_blocker": closing.block,
        "release": closing.release,
        "edit_required_skills": lambda complaint_id: SetWorkOrderRequiredSkills(
            closing.uow
        ).execute(
            closing.admin,
            closing.order(complaint_id).id,
            [],
            expected_version=closing.order(complaint_id).version,
        ),
    }


def _offered(http: Http, closing: Closing, complaint_id: UUID) -> set[str]:
    """Everything that the API offers to the three people together."""
    paths = [(role, f"/complaints/{complaint_id}") for role in (Role.CUSTOMER, Role.ADMIN)]
    if closing.orders(complaint_id):
        order = f"/work-orders/{closing.order(complaint_id).id}"
        paths += [(role, order) for role in (Role.TECHNICIAN, Role.ADMIN)]
    answers = [http(role, path) for role, path in paths]
    # A technician without the job gets 404 and so no actions.
    return {
        action
        for answer in answers
        if answer.status_code == 200
        for action in answer.json()["allowed_actions"]
    }


@pytest.mark.parametrize("status", C)
def test_exactly_the_offered_actions_work(
    http: Http, closing: Closing, status: ComplaintStatus, tmp_path: Path
) -> None:
    """The app offers nothing that the backend refuses, and hides nothing that it allows."""
    steps = _steps(closing, tmp_path)
    closing.play()
    complaint_id = closing.at(status)
    has_order = bool(closing.orders(complaint_id))
    offered = _offered(http, closing, complaint_id)
    # One endpoint does both, and which one it is depends on the status.
    if offered & {"cancel", "ask_to_cancel"}:
        del steps[({"cancel", "ask_to_cancel"} - offered).pop()]
    # Here, reopening counts as the answer "not fixed", which is already offered.
    if "confirm_resolution" in offered:
        del steps["reopen"]

    for name in steps.keys() - offered:
        if has_order or name not in WORK_STEPS:
            with pytest.raises(AppError):
                steps[name](complaint_id)
    assert closing.complaint_status(complaint_id) is status

    for name in steps.keys() & offered:
        closing.play()
        steps[name](closing.at(status))
    assert offered - steps.keys() <= {"report_again"}


def test_a_report_that_did_not_fix_it_offers_a_release(http: Http, closing: Closing) -> None:
    complaint_id = closing.reported(NOT_FIXED)
    (review,) = http(Role.ADMIN, "/reviews/pending?type=report").json()["items"]

    details = http(Role.ADMIN, f"/reviews/{review['review_id']}").json()
    assert details["allowed_actions"] == ["request_changes"]
    order = http(Role.ADMIN, f"/work-orders/{details['work_order_id']}").json()
    assert order["allowed_actions"] == ["release"]
    closing.release(complaint_id)
    assert http(Role.ADMIN, f"/reviews/{review['review_id']}").json()["allowed_actions"] == []


def test_what_a_question_offers_to_each_role(http: Http, closing: Closing) -> None:
    def offered(role: Role, question_id: UUID) -> list[str]:
        actions: list[str] = http(role, f"/information-requests/{question_id}").json()[
            "allowed_actions"
        ]
        return actions

    _, to_customer = closing.intake.asked()
    assert offered(Role.CUSTOMER, to_customer) == ["answer"]
    assert offered(Role.ADMIN, to_customer) == ["cancel_question"]
    closing.intake.answer(to_customer)
    assert offered(Role.CUSTOMER, to_customer) == []

    complaint_id = closing.reported(INCOMPLETE)
    to_technician = closing.question(complaint_id).id
    assert offered(Role.TECHNICIAN, to_technician) == ["answer"]
    (listed,) = http(
        Role.TECHNICIAN, "/information-requests?status=open&addressee=technician"
    ).json()["items"]
    assert (listed["id"], listed["allowed_actions"]) == (str(to_technician), ["answer"])
    (job,) = http(Role.TECHNICIAN, "/work-orders/assigned?status=active").json()["items"]
    assert job["allowed_actions"] == [
        "add_update",
        "add_files",
        "submit_completion",
        "report_blocker",
    ]
