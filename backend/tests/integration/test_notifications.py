"""Who hears of what in the app (ADR 0015, Part C)."""

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.create import CreateComplaint, NewComplaint
from app.application.context import ActorContext
from app.application.notifications.cleanup import DeleteOldNotifications
from app.application.notifications.ports import NewNotification, NotificationRecord
from app.application.notifications.read import (
    CountUnreadNotifications,
    ListNotifications,
    MarkAllNotificationsRead,
    MarkNotificationRead,
)
from app.application.permissions import permissions_for
from app.application.reviews.assignment_decisions import RejectAssignment
from app.application.reviews.cancellation_decisions import ApproveCancellation, RejectCancellation
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.report_decisions import AcceptReport, RequestReportChanges
from app.common.exceptions import NotFoundError
from app.domain.complaints.enums import ComplaintStatus
from app.domain.notifications.enums import NotificationType
from app.domain.notifications.rules import NOTIFICATION_DAYS
from app.domain.organizations.enums import MembershipStatus, Role, StaffRole, UserStatus
from app.domain.work_orders.enums import CompletionOutcome
from app.infrastructure.database.models import (
    ApprovalRequest,
    CustomerAccount,
    CustomerAccountMember,
    Notification,
    OrganizationMember,
    User,
    WorkOrderBlocker,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.infrastructure.repositories.notifications import SqlNotificationDirectory
from tests.integration.signin import error_code
from tests.integration.test_closing import Closing
from tests.integration.test_intake import Http, key, make_intake, together
from tests.integration.test_work import INCOMPLETE
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
N = NotificationType
NOT_FIXED = CompletionOutcome.NOT_FIXED
PATH = "/notifications"


class People(Closing):
    """The three people of the world, a second contact of the customer, and a second admin."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.colleague = self.contact()
        self.other_admin = self.staff_admin()

    def user(self, status: UserStatus = UserStatus.ACTIVE) -> UUID:
        with self.session_factory.begin() as session:
            user = User(
                email=f"{uuid4().hex}@example.test",
                display_name="Somebody",
                clerk_user_id=f"user_{uuid4().hex}",
                status=status,
            )
            session.add(user)
            session.flush()
            return user.id

    def contact(
        self,
        status: MembershipStatus = MembershipStatus.ACTIVE,
        *,
        user: UserStatus = UserStatus.ACTIVE,
        account_id: UUID | None = None,
    ) -> ActorContext:
        account_id = account_id or self.world.ids[CustomerAccount]
        user_id = self.user(user)
        with self.session_factory.begin() as session:
            session.add(
                CustomerAccountMember(
                    organization_id=self.world.organization_id,
                    customer_account_id=account_id,
                    user_id=user_id,
                    status=status,
                )
            )
        return self.world.person(Role.CUSTOMER, user_id=user_id, accounts={account_id})

    def staff_admin(self, status: MembershipStatus = MembershipStatus.ACTIVE) -> ActorContext:
        user_id = self.user()
        with self.session_factory.begin() as session:
            session.add(
                OrganizationMember(
                    organization_id=self.world.organization_id,
                    user_id=user_id,
                    role=StaffRole.ADMIN,
                    status=status,
                )
            )
        return self.world.person(Role.ADMIN, user_id=user_id)

    def other_account(self) -> UUID:
        with self.session_factory.begin() as session:
            account = CustomerAccount(
                organization_id=self.world.organization_id,
                name=f"Account {uuid4().hex[:6]}",
                account_ref=f"C-{uuid4().hex[:8]}",
            )
            session.add(account)
            session.flush()
            return account.id

    # --- Looking --------------------------------------------------------------------------

    def rows(self, *types: NotificationType) -> list[Notification]:
        """Without the one that the world was made with."""
        with self.session_factory() as session:
            statement = select(Notification).where(
                Notification.organization_id == self.world.organization_id,
                Notification.id != self.world.ids[Notification],
            )
            if types:
                statement = statement.where(Notification.type.in_(types))
            return list(session.scalars(statement))

    def heard(self, action: Callable[[], object]) -> Counter[tuple[NotificationType, str]]:
        """What the action, and the workflow after it, told to whom."""
        before = {row.id for row in self.rows()}
        action()
        self.play()
        names = {
            self.customer.user_id: "customer",
            self.colleague.user_id: "colleague",
            self.admin.user_id: "admin",
            self.other_admin.user_id: "other admin",
            self.technician.user_id: "technician",
        }
        return Counter(
            (row.type, names.get(row.recipient_user_id, "somebody else"))
            for row in self.rows()
            if row.id not in before
        )

    def list(self, actor: ActorContext, **options: Any) -> list[NotificationRecord]:
        return list(ListNotifications(self.uow).execute(actor, **{"limit": 100, **options}))

    def unread(self, actor: ActorContext) -> int:
        return CountUnreadNotifications(self.uow).execute(actor)


CUSTOMERS = ("customer", "colleague")
ADMINS = ("admin", "other admin")


def told(*what: tuple[NotificationType, tuple[str, ...] | str]) -> Counter[Any]:
    return Counter(
        (type_, person)
        for type_, people in what
        for person in ((people,) if isinstance(people, str) else people)
    )


@pytest.fixture
def people(session_factory: Factory, org_a: World) -> People:
    return People(make_intake(session_factory, org_a))


# --- Who hears of what --------------------------------------------------------------------


def test_the_normal_way_from_the_report_of_a_problem_to_its_end(people: People) -> None:
    """Every step twice through the workflow, as in all these tests (``Work.play``)."""
    ids: list[UUID] = []

    def create() -> None:
        ids.append(people.intake.create(confirm_not_duplicate=True).complaint_id)

    assert people.heard(create) == told((N.COMPLAINT_REPORTED, ADMINS))
    complaint_id = ids[0]
    # The admin who approved is told to choose a technician: the workflow asks for that.
    assert people.heard(lambda: people.intake.decide(ApproveComplaint, complaint_id)) == told(
        (N.COMPLAINT_ACCEPTED, CUSTOMERS), (N.TECHNICIAN_NEEDED, ADMINS)
    )
    assert people.heard(lambda: people.assign(complaint_id)) == told(
        (N.TECHNICIAN_ASSIGNED, CUSTOMERS), (N.JOB_ASSIGNED, "technician")
    )
    assert people.heard(lambda: people.start(complaint_id)) == told((N.WORK_STARTED, CUSTOMERS))
    assert people.heard(lambda: people.submit(complaint_id)) == told((N.REPORT_SUBMITTED, ADMINS))
    accept = people.heard(lambda: _accept(people, complaint_id))
    assert accept == told((N.WORK_FINISHED, CUSTOMERS))
    # The colleague hears nothing: the list of the owner has no such message.
    assert people.heard(lambda: people.confirm(complaint_id)) == told(
        (N.COMPLAINT_COMPLETED, ADMINS)
    )


def _accept(people: People, complaint_id: UUID) -> None:
    people.decide(AcceptReport, complaint_id)


Case = tuple[C, Callable[[People, UUID], object], Counter[Any]]
CASES: dict[str, Case] = {
    "not accepted": (
        C.PENDING_ADMIN_REVIEW,
        lambda p, c: p.intake.decide(RejectComplaint, c),
        told((N.COMPLAINT_NOT_ACCEPTED, CUSTOMERS)),
    ),
    "a question to the customer": (
        C.PENDING_ADMIN_REVIEW,
        lambda p, c: p.intake.decide(RequestComplaintChanges, c, "Which room?"),
        told((N.QUESTION_ASKED, CUSTOMERS)),
    ),
    # The complaint is not new then.
    "the customer answers": (
        C.AWAITING_CUSTOMER_INFO,
        lambda p, c: p.intake.answer(p.question(c).id),
        told(),
    ),
    "the recommendation is refused": (
        C.PENDING_ASSIGNMENT_APPROVAL,
        lambda p, c: p.decide(RejectAssignment, c),
        told((N.TECHNICIAN_NEEDED, ADMINS)),
    ),
    "a blocker": (
        C.IN_PROGRESS,
        lambda p, c: p.block(c),
        told((N.JOB_BLOCKED, ADMINS)),
    ),
    "something is missing in the report": (
        C.IN_PROGRESS,
        lambda p, c: p.submit(c, INCOMPLETE),
        told((N.REPORT_INCOMPLETE, "technician")),
    ),
    # The customer hears nothing: this is inner work.
    "the report comes back": (
        C.PENDING_REPORT_REVIEW,
        lambda p, c: p.decide(RequestReportChanges, c),
        told((N.REPORT_RETURNED, "technician")),
    ),
    "the job is taken away": (
        C.ASSIGNED,
        lambda p, c: p.release(c),
        told((N.JOB_TAKEN_AWAY, "technician"), (N.TECHNICIAN_NEEDED, ADMINS)),
    ),
    "the customer cancels before the work": (
        C.ASSIGNED,
        lambda p, c: p.cancel(c),
        told((N.JOB_CANCELLED, "technician")),
    ),
    "we cancel": (
        C.ASSIGNED,
        lambda p, c: p.admin_cancel(c),
        told((N.COMPLAINT_CANCELLED, CUSTOMERS), (N.JOB_CANCELLED, "technician")),
    ),
    "we cancel during the work": (
        C.IN_PROGRESS,
        lambda p, c: p.admin_cancel(c),
        told((N.COMPLAINT_CANCELLED, CUSTOMERS), (N.JOB_CANCELLED, "technician")),
    ),
    "a duplicate": (
        C.PENDING_ADMIN_REVIEW,
        lambda p, c: p.duplicate(c, p.at(C.PENDING_ADMIN_REVIEW)),
        told((N.COMPLAINT_REPORTED, ADMINS), (N.COMPLAINT_CANCELLED, CUSTOMERS)),
    ),
    "a request to cancel": (
        C.IN_PROGRESS,
        lambda p, c: p.ask_to_cancel(c),
        told((N.CANCELLATION_REQUESTED, ADMINS)),
    ),
    "no answer for seven days": (
        C.AWAITING_CUSTOMER_CONFIRMATION,
        lambda p, c: p.time_out(c),
        told((N.COMPLAINT_CLOSED, CUSTOMERS), (N.COMPLAINT_COMPLETED, ADMINS)),
    ),
    "it is not fixed": (
        C.AWAITING_CUSTOMER_CONFIRMATION,
        lambda p, c: p.confirm(c, NOT_FIXED, comment="It leaks again."),
        told((N.COMPLAINT_REOPENED, ADMINS)),
    ),
    "opened again": (
        C.COMPLETED,
        lambda p, c: p.reopen(c),
        told((N.COMPLAINT_REOPENED, ADMINS)),
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_who_hears_of_a_change(people: People, name: str) -> None:
    status, action, expected = CASES[name]
    complaint_id = people.at(status)

    # Whoever acts is one of the names, so a message to themselves would be seen here.
    assert people.heard(lambda: action(people, complaint_id)) == expected


def test_a_refused_reopening_is_not_a_completed_complaint(people: People) -> None:
    complaint_id = people.completed()
    people.reopen(complaint_id)

    assert people.heard(lambda: people.intake.decide(RejectComplaint, complaint_id)) == told(
        (N.REOPENING_REFUSED, CUSTOMERS)
    )


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (RejectCancellation, told((N.CANCELLATION_REFUSED, CUSTOMERS))),
        (
            ApproveCancellation,
            told((N.COMPLAINT_CANCELLED, CUSTOMERS), (N.JOB_CANCELLED, "technician")),
        ),
    ],
)
def test_the_answer_to_a_request_to_cancel(
    people: People, answer: Any, expected: Counter[Any]
) -> None:
    complaint_id = people.started()
    people.ask_to_cancel(complaint_id)

    assert people.heard(lambda: people.answer_cancellation(answer, complaint_id)) == expected


def test_a_reopened_complaint_is_accepted_like_a_new_one(people: People) -> None:
    complaint_id = people.completed()
    people.reopen(complaint_id)

    heard = people.heard(lambda: people.intake.decide(ApproveComplaint, complaint_id))

    assert heard == told((N.COMPLAINT_ACCEPTED, CUSTOMERS), (N.TECHNICIAN_NEEDED, ADMINS))


def test_nobody_hears_of_their_own_action_in_any_role(people: People) -> None:
    """An admin who is also a contact of the customer, and the technician of the job."""
    account_id = people.world.ids[CustomerAccount]
    with people.session_factory.begin() as session:
        session.add(
            CustomerAccountMember(
                organization_id=people.world.organization_id,
                customer_account_id=account_id,
                user_id=people.world.admin_id,
                status=MembershipStatus.ACTIVE,
            )
        )
    complaint_id = people.at(C.PENDING_ADMIN_REVIEW)

    people.intake.decide(ApproveComplaint, complaint_id)

    assert {row.recipient_user_id for row in people.rows(N.COMPLAINT_ACCEPTED)} == {
        people.customer.user_id,
        people.colleague.user_id,
    }


# --- Who does not -------------------------------------------------------------------------


def test_only_people_who_can_sign_in_and_belong_to_it(people: People, org_b: World) -> None:
    outsiders = [
        people.contact(MembershipStatus.INACTIVE),
        people.contact(user=UserStatus.DISABLED),
        people.contact(account_id=people.other_account()),
        people.staff_admin(MembershipStatus.INACTIVE),
    ]

    people.completed()

    known = {
        actor.user_id
        for actor in (
            people.customer,
            people.colleague,
            people.admin,
            people.other_admin,
            people.technician,
        )
    }
    assert {row.recipient_user_id for row in people.rows()} == known
    for outsider in outsiders:
        assert people.list(outsider) == []
    for role in Role:
        assert people.unread(org_b.person(role)) == 0


def test_the_same_person_in_another_organization_sees_nothing(people: People, org_b: World) -> None:
    people.at(C.PENDING_ADMIN_REVIEW)
    assert people.unread(people.admin) == 1

    elsewhere = org_b.person(Role.ADMIN, user_id=people.world.admin_id)

    assert people.list(elsewhere) == []
    assert people.unread(elsewhere) == 0


def test_a_released_technician_keeps_the_message_but_not_the_way_to_the_job(
    people: People,
) -> None:
    complaint_id = people.started()
    order = people.order(complaint_id)
    (assigned,) = people.list(people.technician)
    assert (assigned.work_order_id, assigned.work_order_reference) == (order.id, order.reference)

    people.release(complaint_id)
    people.play()
    second, second_id = people.second_technician()
    people.assign(complaint_id, second_id)
    people.start(complaint_id, actor=second)
    people.submit(complaint_id, INCOMPLETE, actor=second)
    people.play()

    taken_away, assigned = people.list(people.technician)
    assert (taken_away.type, assigned.type) == (N.JOB_TAKEN_AWAY, N.JOB_ASSIGNED)
    assert (taken_away.work_order_id, assigned.work_order_id) == (None, None)
    # What came after the release is only for the technician who has the job now.
    assert [row.type for row in people.list(second)] == [N.REPORT_INCOMPLETE, N.JOB_ASSIGNED]
    assert all(row.work_order_id == order.id for row in people.list(second))


def test_who_loses_a_role_or_an_account_no_longer_sees_what_was_said_in_it(
    people: People,
) -> None:
    people.approved()
    assert people.unread(people.customer) == 1

    left = people.world.person(Role.CUSTOMER, accounts=set())
    now_a_technician = people.world.person(Role.TECHNICIAN, user_id=people.world.admin_id)

    assert people.list(left) == []
    assert people.list(now_a_technician) == []
    with pytest.raises(NotFoundError):
        MarkNotificationRead(people.uow).execute(left, people.list(people.customer)[0].id)


# --- Exactly once, or not at all ----------------------------------------------------------


def test_repeated_requests_tell_it_once(people: People) -> None:
    same = key()
    create = {"key": same, "confirm_not_duplicate": True}
    together(*[lambda: people.intake.create(**create)] * 4)
    complaint_id = people.intake.create(**create).complaint_id
    assert len(people.rows()) == len(ADMINS)

    version, again = people.intake.review(complaint_id).version, key()
    for _ in range(2):
        people.intake.decide(ApproveComplaint, complaint_id, version=version, key=again)
    assert len(people.rows(N.COMPLAINT_ACCEPTED)) == len(CUSTOMERS)

    people.play()
    people.assign(complaint_id)
    people.start(complaint_id)
    blocker = key()
    for _ in range(2):
        people.block(complaint_id, key=blocker)
    assert len(people.rows(N.JOB_BLOCKED)) == len(ADMINS)


def test_the_database_keeps_a_second_one_about_the_same_record_out(people: People) -> None:
    complaint_id = people.at(C.PENDING_ADMIN_REVIEW)
    new = NewNotification(
        type=N.COMPLAINT_REPORTED,
        source_id=people.intake.review(complaint_id).id,
        complaint_id=complaint_id,
    )

    def add() -> None:
        with people.uow(people.workflow) as uow:
            uow.notifications.add(new)
            uow.commit()

    together(*[add] * 4)

    assert len(people.rows()) == len(ADMINS)


def test_a_change_that_is_rolled_back_tells_nobody(
    people: People, monkeypatch: pytest.MonkeyPatch
) -> None:
    complaint_id = people.started()
    before = people.intake.counts()

    seen: list[int] = []

    def fail(uow: Any) -> None:
        # They were written, in this transaction.
        seen.append(
            uow._session.scalar(
                select(func.count())
                .select_from(Notification)
                .where(Notification.type.in_([N.JOB_BLOCKED, N.CANCELLATION_REQUESTED]))
                .where(Notification.complaint_id == complaint_id)
            )
        )
        raise RuntimeError("the connection is gone")

    with monkeypatch.context() as patch:
        patch.setattr(SqlUnitOfWork, "commit", fail)
        for change in (people.block, people.ask_to_cancel):
            with pytest.raises(RuntimeError):
                change(complaint_id)

    assert seen == [len(ADMINS)] * 2
    assert people.intake.counts() == before
    with people.session_factory() as session:
        assert not session.scalars(
            select(WorkOrderBlocker).where(
                WorkOrderBlocker.organization_id == people.world.organization_id,
                WorkOrderBlocker.id != people.world.ids.get(WorkOrderBlocker),
            )
        ).all()


# --- Reading ------------------------------------------------------------------------------


def _many(people: People, count: int) -> list[UUID]:
    """All saved at the same moment, which must not matter."""
    at, complaint_id = datetime.now(UTC), people.at(C.PENDING_ADMIN_REVIEW)
    with people.session_factory.begin() as session:
        session.execute(
            update(Notification)
            .where(Notification.organization_id == people.world.organization_id)
            .values(created_at=at - timedelta(days=1), read_at=at)
        )
        session.add_all(
            Notification(
                organization_id=people.world.organization_id,
                recipient_user_id=people.world.admin_id,
                role=Role.ADMIN,
                type=N.JOB_BLOCKED,
                source_id=uuid4(),
                complaint_id=complaint_id,
                created_at=at,
            )
            for _ in range(count)
        )
    return sorted((row.id for row in people.rows(N.JOB_BLOCKED)), reverse=True)


def test_pages_have_every_notification_once(people: People) -> None:
    expected = _many(people, 7)

    seen: list[UUID] = []
    while page := people.list(
        people.admin, limit=3, after_id=seen[-1] if seen else None, only_unread=True
    ):
        seen += [row.id for row in page]

    assert seen == expected
    assert len(people.list(people.admin)) == 8  # And the older one, which was read.


def test_mark_all_leaves_out_what_came_after_the_newest_one_on_the_screen(
    people: People,
) -> None:
    ids = _many(people, 5)

    unread = MarkAllNotificationsRead(people.uow).execute(people.admin, ids[2])

    assert unread == people.unread(people.admin) == 2
    assert [row.id for row in people.list(people.admin, only_unread=True)] == ids[:2]


def test_the_first_time_that_it_was_read_stays(people: People) -> None:
    people.at(C.PENDING_ADMIN_REVIEW)
    (row,) = people.list(people.admin)
    assert MarkNotificationRead(people.uow).execute(people.admin, row.id) == 0
    (read,) = people.list(people.admin)

    MarkNotificationRead(people.uow).execute(people.admin, row.id)

    assert read.read_at is not None
    assert people.list(people.admin) == [read]
    # The other admin has their own.
    assert people.unread(people.other_admin) == 1


def test_one_person_in_two_roles_gets_one_list(people: People) -> None:
    both = ActorContext(
        actor_type=people.admin.actor_type,
        user_id=people.admin.user_id,
        organization_id=people.admin.organization_id,
        source=people.admin.source,
        roles=frozenset({Role.ADMIN, Role.TECHNICIAN}),
        permissions=permissions_for([Role.ADMIN, Role.TECHNICIAN]),
    )
    complaint_id = people.started()
    with people.uow(people.workflow) as uow:
        uow.notifications.add(
            NewNotification(
                type=N.JOB_ASSIGNED,
                source_id=uuid4(),
                work_order_id=people.order(complaint_id).id,
            ),
            only_to=people.world.admin_id,
        )
        uow.commit()

    assert {row.role for row in people.list(both)} == {Role.ADMIN, Role.TECHNICIAN}
    assert {row.role for row in people.list(people.admin)} == {Role.ADMIN}


# --- Over HTTP ----------------------------------------------------------------------------


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def test_the_list_over_http(http: Http, people: People) -> None:
    complaint_id = people.reported()
    order = people.order(complaint_id)
    reference = people.intake.row(complaint_id).reference

    customer = http(Role.CUSTOMER, f"{PATH}?unread=true").json()["items"]
    technician = http(Role.TECHNICIAN, PATH).json()["items"]
    admin = http(Role.ADMIN, PATH).json()["items"]

    assert [row["type"] for row in customer] == [
        N.WORK_STARTED,
        N.TECHNICIAN_ASSIGNED,
        N.COMPLAINT_ACCEPTED,
    ]
    # Nothing inner reaches the customer: no job, no review, and no text at all.
    assert all(
        row
        == {
            "notification_id": row["notification_id"],
            "type": row["type"],
            "area": "customer",
            "complaint_id": str(complaint_id),
            "work_order_id": None,
            "review_id": None,
            "reference": reference,
            "closes_at": None,
            "created_at": row["created_at"],
            "read_at": None,
        }
        for row in customer
    )
    (job,) = technician
    assert (job["type"], job["work_order_id"], job["complaint_id"], job["reference"]) == (
        N.JOB_ASSIGNED,
        str(order.id),
        None,
        order.reference,
    )
    assert [row["type"] for row in admin] == [
        N.REPORT_SUBMITTED,
        N.TECHNICIAN_NEEDED,
        N.COMPLAINT_REPORTED,
    ]
    with people.session_factory() as session:
        for row in admin:
            review = session.get_one(ApprovalRequest, UUID(row["review_id"]))
            assert review.complaint_id == complaint_id
        assert all(row["work_order_id"] is None for row in admin)


def test_the_number_and_marking_over_http(http: Http, people: People) -> None:
    people.approved()
    first = http(Role.ADMIN, f"{PATH}?limit=1").json()
    second = http(Role.ADMIN, f"{PATH}?limit=1&cursor={first['next_cursor']}").json()
    newest, oldest = first["items"][0], second["items"][0]
    assert (newest["type"], oldest["type"]) == (N.TECHNICIAN_NEEDED, N.COMPLAINT_REPORTED)
    assert second["next_cursor"] is None
    assert http(Role.ADMIN, f"{PATH}/unread").json() == {"unread": 2}

    one = http(Role.ADMIN, f"{PATH}/{oldest['notification_id']}/read", method="PUT")
    assert (one.status_code, one.json()) == (200, {"unread": 1})
    everything = http(
        Role.ADMIN, f"{PATH}/read", {"up_to": newest["notification_id"]}, method="PUT"
    )
    assert (everything.status_code, everything.json()) == (200, {"unread": 0})


def test_those_of_others_are_not_found(http: Http, people: People) -> None:
    people.approved()
    (theirs,) = people.list(people.colleague)
    (of_admin, *_) = people.list(people.admin)

    for role in (Role.CUSTOMER, Role.TECHNICIAN):
        for foreign in (theirs.id, of_admin.id, uuid4()):
            one = http(role, f"{PATH}/{foreign}/read", method="PUT")
            everything = http(role, f"{PATH}/read", {"up_to": str(foreign)}, method="PUT")
            assert error_code(one) == error_code(everything) == (404, "NOT_FOUND")

    assert people.unread(people.colleague) == 1
    assert people.unread(people.admin) == 2


# --- After 90 days ------------------------------------------------------------------------


def test_they_are_deleted_after_90_days_read_or_not(
    people: People, org_b: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.application.notifications.cleanup.DELETED_AT_ONCE", 2)
    old = _many(people, 5)
    other = make_intake(people.session_factory, org_b)
    CreateComplaint(other.uow).execute(
        other.customer,
        NewComplaint(description="It hums.", asset_id=other.asset_id),
        idempotency_key=key(),
    )
    now = datetime.now(UTC)
    limit = now - timedelta(days=NOTIFICATION_DAYS)
    with people.session_factory.begin() as session:
        for days, ids in ((-1, old[:3]), (1, old[3:])):
            session.execute(
                update(Notification)
                .where(Notification.id.in_(ids))
                .values(created_at=limit + timedelta(days=days))
            )
    cleanup = DeleteOldNotifications(SqlNotificationDirectory(people.session_factory), people.uow)

    # The database is shared with other tests, but nothing else there is so old.
    assert cleanup.execute(now=now) == 3
    assert cleanup.execute(now=now) == 0

    assert {row.id for row in people.rows(N.JOB_BLOCKED)} == set(old[3:])
    with people.session_factory() as session:
        assert session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.organization_id == org_b.organization_id,
                Notification.type == N.COMPLAINT_REPORTED,
            )
        )
