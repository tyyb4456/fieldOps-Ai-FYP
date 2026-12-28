"""Who may call which endpoint (Doc 04 §6, Doc 11 §4). One row for each, over HTTP.

Each row is tried by ten: nobody, and nine people. Three of them belong to the record (an admin, a
customer, a technician), three have the same roles in the same organization but another customer
account and other jobs, and three belong to another organization.

- Without a sign-in: 401.
- With a role that may not: 403.
- With the role, but the record of somebody else: 404, as if it did not exist.
- Otherwise not one of these. What a change answers (409, for example) depends on the state.

A new endpoint without a row fails, and so does a row without an endpoint.
"""

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.auth import build_auth
from app.application.imports.ports import RowProblem
from app.application.knowledge.originals import original_key
from app.common.types import ActorType
from app.config import ChatResponder, Settings
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.evidence.enums import EvidenceStatus, FileUse
from app.domain.knowledge.documents import VersionStatus
from app.domain.organizations.enums import MembershipStatus, Role, StaffRole, UserStatus
from app.domain.setup.imports import RowAction
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.models import (
    AgentRun,
    ApprovalRequest,
    Asset,
    AssetType,
    AuditEvent,
    Complaint,
    Conversation,
    CustomerAccount,
    CustomerAccountMember,
    EvidenceItem,
    ImportJob,
    ImportRowRecord,
    InformationRequest,
    IngestionJob,
    KnowledgeDocument,
    KnowledgeDocVersion,
    Notification,
    NotificationEmail,
    OrganizationMember,
    PreparedAction,
    ServiceRegion,
    Skill,
    TechnicianAssignment,
    TechnicianProfile,
    TechnicianTimeOff,
    User,
    UserInvitation,
    WorkOrder,
    WorkOrderBlocker,
)
from app.main import create_app
from tests.clerk import build_verifier, claims, key_server, sign
from tests.images import photo
from tests.integration.signin import KEY, FakeClerk
from tests.integration.world import World, build_world
from tests.unit.test_authorization_guards import _routes

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
A, C, T = Role.ADMIN, Role.CUSTOMER, Role.TECHNICIAN
EVERYBODY = frozenset(Role)
PDF = ("manual.pdf", b"%PDF-1.7\n%%EOF\n", "application/pdf")


class Whose(Enum):
    # The endpoint names no record. Everybody with the role gets their own answer.
    NOBODYS = "nobody's"
    # Everybody of the organization who has the role.
    ORGANIZATION = "organization"
    # Admins, the customer account of the complaint, and the technician of the job.
    COMPLAINT = "complaint"
    # Only this one person, also among admins.
    PERSON = "person"


# --- The people -----------------------------------------------------------------------------


@dataclass(frozen=True)
class House:
    """An organization with two people of each role, and somebody of each in another one."""

    world: World
    other: World
    # The second three: another admin, another customer account, another technician.
    seconds: Mapping[Role, str]
    # The other review is about the complaint.
    assignment_review: str

    def id(self, model: type[TenantBase]) -> str:
        return str(self.world.ids[model])


def _second(session: Session, world: World, role: Role) -> str:
    user = User(
        email=f"second-{uuid4().hex}@example.test",
        display_name="Second",
        clerk_user_id=f"user_{uuid4().hex}",
        status=UserStatus.ACTIVE,
    )
    session.add(user)
    session.flush()
    own = {"organization_id": world.organization_id}
    if role is C:
        account = CustomerAccount(**own, name="Globex", account_ref=f"C-{uuid4().hex[:8]}")
        session.add(account)
        session.flush()
        session.add(
            CustomerAccountMember(
                **own,
                customer_account_id=account.id,
                user_id=user.id,
                status=MembershipStatus.ACTIVE,
            )
        )
    else:
        session.add(
            OrganizationMember(
                **own, user_id=user.id, role=StaffRole(role), status=MembershipStatus.ACTIVE
            )
        )
    if role is T:
        session.add(TechnicianProfile(**own, user_id=user.id, employee_ref="T-2"))
    assert user.clerk_user_id is not None
    return user.clerk_user_id


@dataclass
class Street:
    factory: Factory
    settings: Settings
    client: TestClient
    # Refused requests change nothing, so all rows can share this one.
    house: House = field(init=False)

    def __post_init__(self) -> None:
        self.house = self.new_house()

    def new_house(self) -> House:
        world, other = build_world(self.factory), build_world(self.factory)
        with self.factory.begin() as session:
            # In the plain world, the technician is only proposed for the job, nothing is published,
            # and the files are not there. Then nobody gets them, and a row would prove nothing.
            job = session.get_one(TechnicianAssignment, world.ids[TechnicianAssignment])
            job.status = AssignmentStatus.ACTIVE
            photo_row = session.get_one(EvidenceItem, world.ids[EvidenceItem])
            photo_row.status = EvidenceStatus.AVAILABLE
            photo_row.submitted_role, photo_row.used_for = C, FileUse.COMPLAINT
            photo_row.used_by_id = photo_row.complaint_id
            self._store(photo_row.storage_key, photo())
            version = session.get_one(KnowledgeDocVersion, world.ids[KnowledgeDocVersion])
            version.status, version.page_count = VersionStatus.PUBLISHED, 1
            version.checked_at = version.published_at = datetime.now(UTC)
            version.index_job_id = world.ids[IngestionJob]
            self._store(original_key(version.storage_key), PDF[1])
            wrong = session.get_one(ImportRowRecord, world.ids[ImportRowRecord])
            wrong.action = RowAction.ERROR
            wrong.errors = [asdict(RowProblem(code="REQUIRED", column="name", message="Missing."))]
            session.get_one(ImportJob, world.ids[ImportJob]).error_count = 1
            choice = ApprovalRequest(
                organization_id=world.organization_id,
                approval_type=ApprovalType.ASSIGNMENT_REVIEW,
                complaint_id=world.ids[Complaint],
                work_order_id=world.ids[WorkOrder],
                attempt=1,
                version=1,
                status=ApprovalStatus.CANCELLED,
                requested_by_type=ActorType.WORKFLOW,
            )
            session.add(choice)
            session.flush()
            seconds = {role: _second(session, world, role) for role in Role}
            return House(world, other, seconds, str(choice.id))

    def _store(self, key: str, content: bytes) -> None:
        path = self.settings.storage_folder / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def audit_entries(self) -> int:
        organizations = [self.house.world.organization_id, self.house.other.organization_id]
        with self.factory() as session:
            return (
                session.scalar(
                    select(func.count(AuditEvent.id)).where(
                        AuditEvent.organization_id.in_(organizations)
                    )
                )
                or 0
            )


@pytest.fixture(scope="module")
def street(db_settings: Settings, session_factory: Factory) -> Iterator[Street]:
    # Somebody must answer in the chat, or nobody can send a message.
    app = create_app(db_settings.model_copy(update={"chat_responder": ChatResponder.STAND_IN}))
    with key_server(KEY) as server:
        app.state.auth = build_auth(build_verifier(server), FakeClerk(), app.state.session_factory)
        with TestClient(app) as client:
            yield Street(session_factory, db_settings, client)


# --- The rows -------------------------------------------------------------------------------

Body = Callable[[House], dict[str, Any]]


@dataclass(frozen=True)
class Row:
    roles: frozenset[Role]
    whose: Whose = Whose.NOBODYS
    body: Body | None = None
    # Of a form with a file.
    form: Mapping[str, str] | None = None
    file: tuple[str, bytes, str] | None = None
    query: Callable[[House], str] = lambda _: ""
    # Records that the first people find in the answer. Nobody else may.
    shows: tuple[type[TenantBase], ...] = ()
    # The one person, for ``Whose.PERSON``.
    owner: Role = C
    # They have the role and the complaint, but this record is not for them.
    hidden_from: frozenset[Role] = frozenset()


def row(*roles: Role, **values: Any) -> Row:
    return Row(roles=frozenset(roles) if roles else EVERYBODY, **values)


def says(**values: Any) -> Body:
    return lambda _: values


def _day(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


ORG, COMPLAINT, PERSON = Whose.ORGANIZATION, Whose.COMPLAINT, Whose.PERSON
VERSION = says(expected_version=1)
WHY = {"reason": "A reason."}
TIME_OFF = says(starts_at=_day(3), ends_at=_day(4), kind="leave")
PHOTO = ("photo.jpg", photo(), "image/jpeg")
DETAILS = (
    '{"title": "Pump", "doc_type": "manual", "publisher": "Acme", "revision": "A",'
    ' "equipment": [{"manufacturer": "Acme", "model": "P-1"}]}'
)
_DOCUMENT = "/knowledge/documents/{document_id}"
_VERSION = f"{_DOCUMENT}/versions/{{version_id}}"
_CHAT = "/conversations/{conversation_id}"
_TECHNICIAN = "/admin/technicians/{technician_id}"

MATRIX: dict[str, Row] = {
    # The person themself
    "GET /me": row(),
    "GET /me/assets": row(C, shows=(Asset,)),
    "PUT /me/email-notifications": row(body=says(enabled=True)),
    "GET /notifications": row(shows=(Notification,)),
    "GET /notifications/unread": row(),
    "PUT /notifications/read": row(
        whose=PERSON, body=lambda house: {"up_to": house.id(Notification)}
    ),
    "PUT /notifications/{notification_id}/read": row(whose=PERSON),
    # Complaints
    "POST /complaints": row(
        C,
        whose=COMPLAINT,
        body=lambda house: {
            "description": "It leaks.",
            "asset_id": house.id(Asset),
            "confirm_not_duplicate": True,
        },
    ),
    "GET /complaints": row(shows=(Complaint,)),
    "GET /complaints/similar": row(
        C, whose=COMPLAINT, query=lambda house: f"?asset_id={house.id(Asset)}"
    ),
    "GET /complaints/{complaint_id}": row(whose=COMPLAINT),
    "GET /complaints/{complaint_id}/timeline": row(whose=COMPLAINT),
    "GET /complaints/{complaint_id}/reports": row(A, C, whose=COMPLAINT),
    "GET /complaints/{complaint_id}/files": row(whose=COMPLAINT),
    "POST /complaints/{complaint_id}/files": row(C, whose=COMPLAINT, form={}, file=PHOTO),
    "POST /complaints/{complaint_id}/notes": row(C, whose=COMPLAINT, body=says(body="Louder.")),
    "POST /complaints/{complaint_id}/cancel": row(
        C, whose=COMPLAINT, body=says(reason_text="Sold.", expected_version=1)
    ),
    "POST /complaints/{complaint_id}/resolution": row(
        C, whose=COMPLAINT, body=says(outcome="fixed", expected_version=1)
    ),
    "POST /complaints/{complaint_id}/reopen": row(
        C, whose=COMPLAINT, body=says(**WHY, expected_version=1)
    ),
    "GET /complaints/{complaint_id}/technician-recommendations": row(A, whose=ORG),
    "GET /files/{file_id}/content": row(whose=COMPLAINT),
    # Questions
    "GET /information-requests": row(shows=(InformationRequest,)),
    "GET /information-requests/{request_id}": row(whose=COMPLAINT, hidden_from=frozenset({T})),
    "POST /information-requests/{request_id}/responses": row(
        C, T, whose=PERSON, body=says(answers={"details": "The left one."})
    ),
    "POST /information-requests/{request_id}/cancel": row(A, whose=ORG, body=says(**WHY)),
    # Jobs
    "GET /work-orders/assigned": row(T, shows=(WorkOrder,)),
    "GET /work-orders/{work_order_id}": row(A, T, whose=COMPLAINT),
    "POST /work-orders/{work_order_id}/start": row(T, whose=COMPLAINT, body=VERSION),
    "POST /work-orders/{work_order_id}/observations": row(
        T, whose=COMPLAINT, body=says(observation_type="note", description="It hums.")
    ),
    "POST /work-orders/{work_order_id}/blockers": row(
        T, whose=COMPLAINT, body=says(reason="no_access", description="Locked.")
    ),
    "POST /work-orders/{work_order_id}/blockers/{blocker_id}/end": row(T, whose=COMPLAINT),
    "POST /work-orders/{work_order_id}/completion": row(T, whose=COMPLAINT, body=VERSION),
    "POST /work-orders/{work_order_id}/files": row(T, whose=COMPLAINT, form={}, file=PHOTO),
    "POST /work-orders/{work_order_id}/release": row(
        A, whose=ORG, body=says(**WHY, expected_version=1)
    ),
    "GET /work-orders/{work_order_id}/required-skills": row(A, whose=ORG),
    "PUT /work-orders/{work_order_id}/required-skills": row(
        A, whose=ORG, body=says(skills=[], expected_version=1)
    ),
    "GET /technician/schedule": row(T),
    "GET /technician/time-off": row(T, shows=(TechnicianTimeOff,)),
    "POST /technician/time-off": row(T, body=TIME_OFF),
    "DELETE /technician/time-off/{time_off_id}": row(T, whose=PERSON, owner=T),
    # Reviews and the lists of the admins
    "GET /reviews/pending": row(A),
    "GET /reviews/{review_id}": row(A, whose=ORG),
    "POST /reviews/{review_id}/decision": row(
        A, whose=ORG, body=says(decision="approve", expected_version=1)
    ),
    "POST /reviews/{review_id}/assignment-decision": row(
        A, whose=ORG, body=says(decision="reject", comment="No.", expected_version=1)
    ),
    "GET /admin/members": row(A, shows=(OrganizationMember,)),
    "PATCH /admin/members/{member_id}": row(
        A, whose=ORG, body=says(**WHY, status="inactive", expected_version=1)
    ),
    "GET /admin/complaints": row(A, shows=(Complaint,)),
    "GET /admin/complaints/unassigned": row(A),
    "GET /admin/complaints/overdue": row(A),
    "GET /admin/complaints/blocked": row(A),
    "GET /admin/complaints/statistics": row(A),
    "PATCH /admin/complaints/{complaint_id}": row(
        A, whose=ORG, body=says(priority="high", expected_version=1)
    ),
    "POST /admin/complaints/{complaint_id}/cancel": row(
        A,
        whose=ORG,
        body=says(reason_code="admin_decision", reason_text="A mistake.", expected_version=1),
    ),
    "GET /admin/complaints/{complaint_id}/possible-originals": row(A, whose=ORG),
    "GET /admin/work-orders": row(A),
    "GET /admin/operations/summary": row(A),
    "GET /admin/emails/failed": row(A),
    "POST /admin/emails/{email_id}/send-again": row(A, whose=ORG),
    # Chats
    # About a complaint. Technicians open one about their job instead.
    "POST /conversations": row(
        A,
        C,
        whose=COMPLAINT,
        body=lambda house: {"scope": "complaint", "complaint_id": house.id(Complaint)},
    ),
    "GET /conversations": row(shows=(Conversation,)),
    f"GET {_CHAT}": row(whose=PERSON),
    f"PATCH {_CHAT}": row(whose=PERSON, body=says(title="Pump", expected_version=1)),
    f"GET {_CHAT}/messages": row(whose=PERSON),
    f"POST {_CHAT}/messages": row(whose=PERSON, body=says(message="Hello?")),
    f"GET {_CHAT}/runs/{{run_id}}/events": row(whose=PERSON),
    f"POST {_CHAT}/runs/{{run_id}}/cancel": row(whose=PERSON),
    f"POST {_CHAT}/runs/{{run_id}}/retry": row(whose=PERSON),
    f"POST {_CHAT}/actions/{{action_id}}/confirm": row(whose=PERSON, body=VERSION),
    f"POST {_CHAT}/actions/{{action_id}}/refuse": row(whose=PERSON),
    # Setup
    "GET /admin/setup/status": row(A),
    "GET /admin/skills": row(A, shows=(Skill,)),
    "POST /admin/skills": row(A, body=says(code="GAS", name="Gas")),
    "PATCH /admin/skills/{skill_id}": row(A, whose=ORG, body=says(name="New", expected_version=1)),
    "GET /admin/regions": row(A, shows=(ServiceRegion,)),
    "POST /admin/regions": row(A, body=says(code="SOUTH", name="South")),
    "PATCH /admin/regions/{region_id}": row(
        A, whose=ORG, body=says(name="New", expected_version=1)
    ),
    "GET /admin/asset-types": row(A, shows=(AssetType,)),
    "POST /admin/asset-types": row(A, body=says(code="FAN", name="Fan")),
    "PATCH /admin/asset-types/{asset_type_id}": row(
        A, whose=ORG, body=says(name="New", expected_version=1)
    ),
    "PUT /admin/asset-types/{asset_type_id}/skills": row(
        A, whose=ORG, body=says(skills=[], expected_version=1)
    ),
    "GET /admin/technicians": row(A, shows=(TechnicianProfile,)),
    "POST /admin/technicians": row(
        A, body=says(employee_ref="T-9", name="Kim", email="kim@example.test")
    ),
    "GET /admin/technicians/availability": row(A, shows=(TechnicianProfile,)),
    f"GET {_TECHNICIAN}": row(A, whose=ORG),
    f"PATCH {_TECHNICIAN}": row(A, whose=ORG, body=says(name="Kim", expected_version=1)),
    f"PUT {_TECHNICIAN}/skills": row(A, whose=ORG, body=says(skills=[], expected_version=1)),
    f"PUT {_TECHNICIAN}/regions": row(A, whose=ORG, body=says(regions=[], expected_version=1)),
    f"PUT {_TECHNICIAN}/work-hours": row(
        A, whose=ORG, body=says(work_hours=[], expected_version=1)
    ),
    f"GET {_TECHNICIAN}/time-off": row(A, whose=ORG),
    f"POST {_TECHNICIAN}/time-off": row(A, whose=ORG, body=TIME_OFF),
    f"DELETE {_TECHNICIAN}/time-off/{{time_off_id}}": row(A, whose=ORG),
    "GET /admin/customers": row(A, shows=(CustomerAccount,)),
    "POST /admin/customers": row(A, body=says(account_ref="C-9", name="Initech")),
    "GET /admin/customers/{customer_id}": row(A, whose=ORG),
    "PATCH /admin/customers/{customer_id}": row(
        A, whose=ORG, body=says(name="New", expected_version=1)
    ),
    "GET /admin/customers/{customer_id}/contacts": row(A, whose=ORG),
    "POST /admin/customers/{customer_id}/contacts": row(
        A, whose=ORG, body=says(name="Kim", email="kim@example.test")
    ),
    "PATCH /admin/customers/{customer_id}/contacts/{user_id}": row(
        A, whose=ORG, body=says(**WHY, status="inactive", expected_version=1)
    ),
    "GET /admin/assets": row(A, shows=(Asset,)),
    "POST /admin/assets": row(
        A,
        whose=ORG,
        body=lambda house: {
            "customer_account_id": house.id(CustomerAccount),
            "asset_type_id": house.id(AssetType),
        },
    ),
    "GET /admin/assets/{asset_id}": row(A, whose=ORG),
    "PATCH /admin/assets/{asset_id}": row(A, whose=ORG, body=says(model="X2", expected_version=1)),
    "GET /admin/invitations": row(A, shows=(UserInvitation,)),
    "POST /admin/invitations": row(
        A, whose=ORG, body=lambda house: {"user_ids": [str(house.world.technician_user_id)]}
    ),
    "POST /admin/invitations/{invitation_id}/resend": row(A, whose=ORG),
    "POST /admin/invitations/{invitation_id}/revoke": row(A, whose=ORG),
    "GET /admin/imports/templates/{import_type}": row(A),
    "GET /admin/imports": row(A, shows=(ImportJob,)),
    "POST /admin/imports": row(
        A, form={"type": "skills"}, file=("skills.csv", b"code,name\nGAS,Gas\n", "text/csv")
    ),
    "GET /admin/imports/{import_id}": row(A, whose=ORG),
    "GET /admin/imports/{import_id}/rows": row(A, whose=ORG),
    "GET /admin/imports/{import_id}/errors.csv": row(A, whose=ORG),
    "POST /admin/imports/{import_id}/commit": row(A, whose=ORG, body=VERSION),
    "POST /admin/imports/{import_id}/cancel": row(A, whose=ORG),
    # Documents
    "GET /knowledge/documents": row(A, shows=(KnowledgeDocument,)),
    "POST /knowledge/documents": row(A, form={"details": DETAILS}, file=PDF),
    f"GET {_DOCUMENT}": row(A, whose=ORG),
    f"PATCH {_DOCUMENT}": row(A, whose=ORG, body=says(title="New", expected_version=1)),
    f"POST {_DOCUMENT}/versions": row(
        A, whose=ORG, form={"details": '{"revision": "B"}'}, file=PDF
    ),
    f"POST {_VERSION}/check": row(A, whose=ORG),
    f"POST {_VERSION}/prepare": row(A, whose=ORG),
    f"GET {_VERSION}/text": row(A, whose=ORG),
    f"GET {_VERSION}/file": row(A, T, whose=ORG),
    f"POST {_VERSION}/publish": row(A, whose=ORG, body=says()),
    f"POST {_VERSION}/revoke": row(A, whose=ORG, body=says(**WHY)),
    f"DELETE {_VERSION}/file": row(A, whose=ORG),
    "POST /knowledge/search": row(
        A,
        T,
        whose=COMPLAINT,
        body=lambda house: {"query": "pump", "work_order_id": house.id(WorkOrder)},
    ),
    "GET /operations/{operation_id}": row(A, whose=ORG),
}

WITHOUT_SIGN_IN = {"GET /health/live", "GET /health/ready", "GET /health/background"}

_RECORDS: dict[str, type[TenantBase]] = {
    "action_id": PreparedAction,
    "asset_id": Asset,
    "asset_type_id": AssetType,
    "blocker_id": WorkOrderBlocker,
    "complaint_id": Complaint,
    "conversation_id": Conversation,
    "customer_id": CustomerAccount,
    "document_id": KnowledgeDocument,
    "email_id": NotificationEmail,
    "file_id": EvidenceItem,
    "import_id": ImportJob,
    "invitation_id": UserInvitation,
    "member_id": OrganizationMember,
    "notification_id": Notification,
    "operation_id": IngestionJob,
    "region_id": ServiceRegion,
    "request_id": InformationRequest,
    "review_id": ApprovalRequest,
    "run_id": AgentRun,
    "skill_id": Skill,
    "technician_id": TechnicianProfile,
    "time_off_id": TechnicianTimeOff,
    "version_id": KnowledgeDocVersion,
    "work_order_id": WorkOrder,
}


def _filled(path: str, house: House) -> str:
    def value(found: re.Match[str]) -> str:
        name = found.group(1)
        if name == "import_type":
            return "skills"
        if name == "user_id":
            return str(house.world.customer_id)
        if path.endswith("/assignment-decision"):
            return house.assignment_review
        return house.id(_RECORDS[name])

    return re.sub(r"\{(\w+)\}", value, path)


def _send(street: Street, endpoint: str, house: House, clerk_user_id: str | None) -> Any:
    """The request is always about the records of ``house.world``, whoever sends it."""
    method, path = endpoint.split(" ")
    wanted = MATRIX[endpoint]
    headers = {"Idempotency-Key": f"key-{uuid4().hex}"} if method == "POST" else {}
    if clerk_user_id is not None:
        headers["Authorization"] = f"Bearer {sign(KEY, claims(clerk_user_id))}"
    return street.client.request(
        method,
        f"/api/v1{_filled(path, house)}{wanted.query(house)}",
        json=None if wanted.body is None else wanted.body(house),
        data=wanted.form,
        files=None if wanted.file is None else {"file": wanted.file},
        headers=headers,
    )


def _answer(response: Any) -> str:
    if response.status_code < 400:
        return "ok"
    return f"{response.status_code} {response.json()['error']['code']}"


def _reaches(wanted: Row, role: Role) -> bool:
    """Whether the first person with this role belongs to the record."""
    if role not in wanted.roles or role in wanted.hidden_from:
        return False
    return wanted.whose is not PERSON or role is wanted.owner


# --- The tests ------------------------------------------------------------------------------

every_endpoint = pytest.mark.parametrize("endpoint", sorted(MATRIX))


def test_every_endpoint_has_a_row_and_every_row_an_endpoint() -> None:
    endpoints = {
        f"{method} {route.path}" for route in _routes() for method in sorted(route.methods or ())
    }
    assert endpoints - WITHOUT_SIGN_IN - set(MATRIX) == set(), "endpoints without a row"
    assert set(MATRIX) - endpoints == set(), "rows without an endpoint"


@every_endpoint
def test_who_is_refused(street: Street, endpoint: str) -> None:
    wanted, house = MATRIX[endpoint], street.house
    before = street.audit_entries()

    def answer(clerk_user_id: str | None) -> str:
        return _answer(_send(street, endpoint, house, clerk_user_id))

    assert answer(None) == "401 AUTHENTICATION_REQUIRED"
    found, expected = {}, {}
    for role in Role:
        people = {
            "first": house.world.clerk[role],
            "second": house.seconds[role],
            "elsewhere": house.other.clerk[role],
        }
        for who, clerk_user_id in people.items():
            if role not in wanted.roles:
                expected[role, who] = "403 PERMISSION_DENIED"
            elif wanted.whose is Whose.NOBODYS:
                continue  # They get their own answer: see the next test.
            elif (who == "first" and _reaches(wanted, role)) or (
                who == "second"
                and (wanted.whose is ORG or (wanted.whose is COMPLAINT and role is A))
            ):
                continue
            else:
                expected[role, who] = "404 NOT_FOUND"
            found[role, who] = answer(clerk_user_id)
    assert found == expected
    assert street.audit_entries() == before


@every_endpoint
def test_who_may(street: Street, endpoint: str) -> None:
    """And in lists, nobody finds something of somebody else."""
    wanted = MATRIX[endpoint]
    changes = not endpoint.startswith("GET")
    for role in sorted(wanted.roles):
        house = street.new_house() if changes else street.house
        if _reaches(wanted, role):
            response = _send(street, endpoint, house, house.world.clerk[role])
            assert _is_let_in(response, changes=changes), (role, response.text)
        if wanted.whose is not Whose.NOBODYS:
            continue
        for who in (house.seconds[role], house.other.clerk[role]):
            response = _send(street, endpoint, house, who)
            assert _is_let_in(response, changes=changes), (role, response.text)
            if who == house.other.clerk[role]:
                for record in house.world.ids.values():
                    assert str(record) not in response.text, role
    for model in wanted.shows:
        _only_theirs(street, endpoint, wanted, model)


def _is_let_in(response: Any, *, changes: bool) -> bool:
    """A wrong body would be refused before anybody looks at the record."""
    if changes:
        return response.status_code not in {400, 401, 403, 404, 405, 422, 500}
    return bool(response.status_code == 200)


# What only some people of an organization see.
_THEIR_OWN: Mapping[type[TenantBase], frozenset[Role]] = {
    Asset: frozenset({C}),
    Complaint: frozenset({C, T}),
    Conversation: frozenset(Role),
    InformationRequest: frozenset({C, T}),
    Notification: frozenset(Role),
    TechnicianTimeOff: frozenset({T}),
    WorkOrder: frozenset({T}),
}


def _only_theirs(street: Street, endpoint: str, wanted: Row, model: type[TenantBase]) -> None:
    house = street.house
    record = house.id(model)
    seen = {
        role: record in _send(street, endpoint, house, house.world.clerk[role]).text
        for role in wanted.roles
    }
    assert any(seen.values()), "nobody finds it, so this row proves nothing"
    for role in wanted.roles & _THEIR_OWN.get(model, frozenset()):
        assert record not in _send(street, endpoint, house, house.seconds[role]).text, role
