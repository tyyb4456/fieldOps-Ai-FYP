"""Emails about notifications (ADR 0015, Part D). ``FakePost`` stands in for the provider."""

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.create import CreateComplaint, NewComplaint
from app.application.notifications.email_events import EMAIL_EVENT, ask_for_email, email_worker
from app.application.notifications.email_ports import EmailMessage
from app.application.notifications.email_sending import AllowedAddresses, ResumeEmails
from app.application.notifications.reminders import SendReminders
from app.application.reviews.cancellation_decisions import RejectCancellation
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.report_decisions import AcceptReport, RequestReportChanges
from app.application.waiting import MAX_ATTEMPTS
from app.common.exceptions import (
    EmailRefusedError,
    PostponedError,
    ServiceUnavailableError,
    UnclearOutcomeError,
)
from app.common.types import OutboxStatus
from app.config import EmailSenderChoice, Settings
from app.domain.complaints.enums import ComplaintStatus, Severity
from app.domain.notifications.emails import KEY_OF_ANOTHER_TEXT
from app.domain.notifications.enums import EmailSkip, EmailStatus, NotificationType
from app.domain.organizations.enums import MembershipStatus, OrganizationStatus, Role, UserStatus
from app.domain.work_orders.enums import CompletionOutcome
from app.infrastructure.database.models import (
    AuditEvent,
    CustomerAccount,
    CustomerAccountMember,
    InformationRequest,
    Notification,
    NotificationEmail,
    Organization,
    OrganizationMember,
    OutboxEvent,
    User,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.infrastructure.outbox.dispatcher import OutboxDispatcher, SavedEvent
from app.infrastructure.repositories.emails import SqlEmailDirectory
from app.infrastructure.repositories.information_requests import SqlQuestionDirectory
from app.workers.jobs import Services, direct_handlers
from tests.integration.signin import error_code
from tests.integration.test_intake import Http, key, make_intake, together
from tests.integration.test_notifications import People
from tests.integration.test_work import INCOMPLETE
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
N = NotificationType
S = EmailStatus
DAY = timedelta(days=1)
REFUSED = EmailRefusedError(details={"error_class": "validation_error"})
FAILED = "/admin/emails/failed"
SWITCH = "/me/email-notifications"


class Crash(BaseException):
    """The process dies. Nothing catches it."""


@dataclass
class FakePost:
    """Implements ``EmailSender``. Like the provider, it sends once for each key."""

    delivered: dict[str, EmailMessage] = field(default_factory=dict)
    # Every request, also a repeated one.
    asked: list[str] = field(default_factory=list)
    # Instead of an answer, and nothing is sent.
    error: BaseException | None = None
    # The email goes out, and this is what we hear of it. Once.
    then: BaseException | None = None
    on_call: Callable[[], object] = lambda: None

    def send(self, message: EmailMessage, *, key: str) -> str | None:
        self.asked.append(key)
        self.on_call()
        if self.error is not None:
            raise self.error
        assert self.delivered.setdefault(key, message) == message
        then, self.then = self.then, None
        if then is not None:
            raise then
        return f"provider-{len(self.delivered)}"


class Mail(People):
    """The people of the notifications, with a worker that sends emails."""

    def __init__(self, intake: Any, services: Services, post: FakePost) -> None:
        super().__init__(intake)
        self.post = post
        self.services = services

    # --- Working --------------------------------------------------------------------------

    def allow(self, *addresses: str, everybody: bool = False) -> None:
        self.services = replace(
            self.services,
            allowed_addresses=AllowedAddresses(only_to=frozenset(addresses), everybody=everybody),
        )

    def work(self) -> None:
        """Everything that is due now, as the dispatcher and the worker do it."""
        handlers = {EMAIL_EVENT: direct_handlers(self.services)[EMAIL_EVENT]}
        OutboxDispatcher(self.session_factory, handlers, self.world.organization_id).run_once()

    def send(self, event: SavedEvent) -> None:
        direct_handlers(self.services)[EMAIL_EVENT](event)

    def later(self, time: timedelta = timedelta(hours=2)) -> None:
        with self.session_factory.begin() as session:
            session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.organization_id == self.world.organization_id)
                .values(available_at=OutboxEvent.available_at - time)
            )

    def age(self, time: timedelta) -> None:
        """All emails of the organization, and their events, are older."""
        organization_id = self.world.organization_id
        with self.session_factory.begin() as session:
            session.execute(
                update(NotificationEmail)
                .where(NotificationEmail.organization_id == organization_id)
                .values(
                    requested_at=NotificationEmail.requested_at - time,
                    updated_at=NotificationEmail.updated_at - time,
                    unclear_since=NotificationEmail.unclear_since - time,
                    claimed_until=NotificationEmail.claimed_until - time,
                )
            )
            session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.organization_id == organization_id)
                .values(
                    available_at=OutboxEvent.available_at - time,
                    dispatched_at=OutboxEvent.dispatched_at - time,
                )
            )

    def resume(self) -> int:
        directory = SqlEmailDirectory(self.session_factory)
        return ResumeEmails(directory, self.uow).execute()

    def remind(self) -> int:
        """How many reminders the regular job wrote for this organization."""
        before = len(self.rows(N.QUESTION_REMINDER, N.CONFIRMATION_REMINDER))
        SendReminders(SqlQuestionDirectory(self.session_factory), self.uow).execute()
        return len(self.rows(N.QUESTION_REMINDER, N.CONFIRMATION_REMINDER)) - before

    def asked_ago(self, complaint_id: UUID, time: timedelta) -> None:
        """The open question of the complaint is so old."""
        question = self.question(complaint_id)
        moved = question.created_at - (datetime.now(UTC) - time)
        with self.session_factory.begin() as session:
            row = session.get_one(InformationRequest, question.id)
            row.created_at -= moved
            if row.due_at is not None:
                row.due_at -= moved

    # --- Looking --------------------------------------------------------------------------

    def emails(self, *types: NotificationType) -> list[NotificationEmail]:
        with self.session_factory() as session:
            statement = (
                select(NotificationEmail)
                .join(Notification, Notification.id == NotificationEmail.notification_id)
                .where(
                    NotificationEmail.organization_id == self.world.organization_id,
                    NotificationEmail.id != self.world.ids[NotificationEmail],
                )
            )
            if types:
                statement = statement.where(Notification.type.in_(types))
            return list(session.scalars(statement))

    def email(self, type_: NotificationType) -> NotificationEmail:
        (one,) = self.emails(type_)
        return one

    def waiting(self) -> list[SavedEvent]:
        """The events of emails that nobody has handled."""
        with self.session_factory() as session:
            rows = session.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.organization_id == self.world.organization_id,
                    OutboxEvent.status == OutboxStatus.PENDING,
                    OutboxEvent.event_type == EMAIL_EVENT,
                )
            )
            return [
                SavedEvent(
                    id=row.id,
                    organization_id=row.organization_id,
                    event_type=row.event_type,
                    aggregate_id=row.aggregate_id,
                    payload=row.payload,
                    correlation_id=row.correlation_id,
                )
                for row in rows
            ]

    def mailed(self, action: Callable[[], object]) -> Counter[tuple[NotificationType, str]]:
        """Who gets an email because of the action, and the workflow after it."""
        before = {one.id for one in self.emails()}
        action()
        self.play()
        names = {
            self.customer.user_id: "reporter",
            self.colleague.user_id: "colleague",
            self.admin.user_id: "admin",
            self.other_admin.user_id: "other admin",
            self.technician.user_id: "technician",
        }
        types = {row.id: (row.type, names[row.recipient_user_id]) for row in self.rows()}
        return Counter(types[one.notification_id] for one in self.emails() if one.id not in before)

    def address(self, user_id: UUID | None) -> str:
        with self.session_factory() as session:
            return session.get_one(User, user_id).email

    def change(self, model: type[Any], id_: UUID, **values: Any) -> None:
        with self.session_factory.begin() as session:
            session.execute(update(model).where(model.id == id_).values(**values))

    def refused_job(self) -> UUID:
        """Nobody could send the email about a new job. The other emails are out."""
        complaint_id = self.approved()
        self.work()
        self.assign(complaint_id)
        self.post.error = REFUSED
        self.work()
        self.post.error = None
        assert self.email(N.JOB_ASSIGNED).status is S.FAILED
        return self.email(N.JOB_ASSIGNED).id


@pytest.fixture
def post() -> FakePost:
    return FakePost()


@pytest.fixture
def mail(session_factory: Factory, org_a: World, db_settings: Settings, post: FakePost) -> Mail:
    services = Services.build(db_settings, session_factory=session_factory, email_sender=post)
    mail = Mail(make_intake(session_factory, org_a), services, post)
    mail.allow(everybody=True)
    return mail


# --- Who gets an email --------------------------------------------------------------------

Case = tuple[C, Callable[[Mail, UUID], object], tuple[tuple[NotificationType, str], ...]]
CASES: dict[str, Case] = {
    "accepted": (C.PENDING_ADMIN_REVIEW, lambda m, c: m.intake.decide(ApproveComplaint, c), ()),
    "not accepted": (
        C.PENDING_ADMIN_REVIEW,
        lambda m, c: m.intake.decide(RejectComplaint, c),
        ((N.COMPLAINT_NOT_ACCEPTED, "reporter"),),
    ),
    "a question": (
        C.PENDING_ADMIN_REVIEW,
        lambda m, c: m.intake.decide(RequestComplaintChanges, c),
        ((N.QUESTION_ASKED, "reporter"),),
    ),
    "the answer": (
        C.AWAITING_CUSTOMER_INFO,
        lambda m, c: m.intake.answer(m.question(c).id),
        (),
    ),
    "a new job": (
        C.PENDING_ASSIGNMENT_APPROVAL,
        lambda m, c: m.assign(c),
        ((N.JOB_ASSIGNED, "technician"),),
    ),
    "the work starts": (C.ASSIGNED, lambda m, c: m.start(c), ()),
    "a blocker": (C.IN_PROGRESS, lambda m, c: m.block(c), ()),
    "a report": (C.IN_PROGRESS, lambda m, c: m.submit(c), ()),
    # The technician sees it at once, in the form.
    "an incomplete report": (C.IN_PROGRESS, lambda m, c: m.submit(c, INCOMPLETE), ()),
    "the report comes back": (
        C.PENDING_REPORT_REVIEW,
        lambda m, c: m.decide(RequestReportChanges, c),
        ((N.REPORT_RETURNED, "technician"),),
    ),
    "finished": (
        C.PENDING_REPORT_REVIEW,
        lambda m, c: m.decide(AcceptReport, c),
        ((N.WORK_FINISHED, "reporter"),),
    ),
    "fixed": (C.AWAITING_CUSTOMER_CONFIRMATION, lambda m, c: m.confirm(c), ()),
    "not fixed": (
        C.AWAITING_CUSTOMER_CONFIRMATION,
        lambda m, c: m.confirm(c, CompletionOutcome.NOT_FIXED, comment="It leaks."),
        (),
    ),
    "closed automatically": (
        C.AWAITING_CUSTOMER_CONFIRMATION,
        lambda m, c: m.time_out(c),
        ((N.COMPLAINT_CLOSED, "reporter"),),
    ),
    "the job is taken away": (
        C.ASSIGNED,
        lambda m, c: m.release(c),
        ((N.JOB_TAKEN_AWAY, "technician"),),
    ),
    # Not to the customer, who did it.
    "the customer cancels": (
        C.ASSIGNED,
        lambda m, c: m.cancel(c),
        ((N.JOB_CANCELLED, "technician"),),
    ),
    "we cancel": (
        C.ASSIGNED,
        lambda m, c: m.admin_cancel(c),
        ((N.COMPLAINT_CANCELLED, "reporter"), (N.JOB_CANCELLED, "technician")),
    ),
    "a request to cancel": (C.IN_PROGRESS, lambda m, c: m.ask_to_cancel(c), ()),
}


@pytest.mark.parametrize("name", CASES)
def test_who_gets_an_email(mail: Mail, name: str) -> None:
    status, action, expected = CASES[name]
    complaint_id = mail.at(status)

    assert mail.mailed(lambda: action(mail, complaint_id)) == Counter(expected)


def test_a_refused_cancellation_and_a_refused_reopening(mail: Mail) -> None:
    started = mail.started()
    mail.ask_to_cancel(started)
    assert mail.mailed(lambda: mail.answer_cancellation(RejectCancellation, started)) == Counter(
        [(N.CANCELLATION_REFUSED, "reporter")]
    )

    completed = mail.completed()
    mail.reopen(completed)
    assert mail.mailed(lambda: mail.intake.decide(RejectComplaint, completed)) == Counter(
        [(N.REOPENING_REFUSED, "reporter")]
    )


@pytest.mark.parametrize("severity", Severity)
def test_admins_get_one_only_for_a_safety_risk(mail: Mail, severity: Severity) -> None:
    def create() -> None:
        mail.intake.create(severity=severity)

    admins = ("admin", "other admin") if severity is Severity.SAFETY_RISK else ()
    assert mail.mailed(create) == Counter((N.COMPLAINT_REPORTED, admin) for admin in admins)


def test_nobody_gets_an_email_about_their_own_action(mail: Mail) -> None:
    """An admin who is also a contact reports a problem, and an admin refuses it."""
    account_id = mail.world.ids[CustomerAccount]
    with mail.session_factory.begin() as session:
        session.add(
            CustomerAccountMember(
                organization_id=mail.world.organization_id,
                customer_account_id=account_id,
                user_id=mail.world.admin_id,
                status=MembershipStatus.ACTIVE,
            )
        )
    as_contact = mail.world.person(Role.CUSTOMER, user_id=mail.world.admin_id)

    def report() -> UUID:
        return (
            CreateComplaint(mail.uow)
            .execute(
                as_contact,
                NewComplaint(
                    description="It leaks.",
                    asset_id=mail.intake.asset_id,
                    severity=Severity.SAFETY_RISK,
                    confirm_not_duplicate=True,
                ),
                idempotency_key=key(),
            )
            .complaint_id
        )

    first, second = report(), report()
    assert mail.mailed(lambda: mail.intake.decide(RejectComplaint, first)) == Counter()
    by_the_other = mail.mailed(
        lambda: mail.intake.decide(RejectComplaint, second, actor=mail.other_admin)
    )

    assert by_the_other == Counter([(N.COMPLAINT_NOT_ACCEPTED, "admin")])
    # And of the safety risk only the other admin heard.
    assert len(mail.emails(N.COMPLAINT_REPORTED)) == 2


# --- What it says -------------------------------------------------------------------------


def test_an_email_has_the_reference_a_sentence_and_a_link(mail: Mail) -> None:
    secret = "Gas smell in the room of Dr. Miller"
    complaint_id = mail.intake.create(
        description=secret, severity=Severity.SAFETY_RISK
    ).complaint_id
    review_id = mail.intake.review(complaint_id).id
    mail.work()
    mail.intake.decide(RequestComplaintChanges, complaint_id, "Which room is it?")
    mail.work()

    messages = list(mail.post.delivered.values())
    assert {one.to for one in messages} == {
        mail.address(actor.user_id) for actor in (mail.admin, mail.other_admin, mail.customer)
    }
    reference = mail.intake.row(complaint_id).reference
    to_customer = messages[-1]
    assert to_customer.subject == f"{reference}: We have a question for you"
    assert to_customer.text == (
        f"{reference}\n\nWe need an answer from you before we can go on.\n\n"
        f"Open it here: http://localhost:5173/customer/complaints/{complaint_id}\n"
    )
    assert f"/admin/reviews/{review_id}\n" in messages[0].text
    for message in messages:
        everything = f"{message.subject} {message.text} {message.html}"
        for word in (secret, "Miller", "Which room", "Acme", "safety", "risk", "@"):
            assert word not in everything


def test_a_technician_gets_the_number_of_the_job(mail: Mail) -> None:
    complaint_id = mail.assigned()
    order = mail.order(complaint_id)
    mail.work()
    (new_job,) = mail.post.delivered.values()
    assert new_job.subject == f"{order.reference}: You have a new job"
    assert f"/technician/jobs/{order.id}\n" in new_job.text

    mail.release(complaint_id)
    mail.work()

    taken_away = list(mail.post.delivered.values())[-1]
    assert taken_away.subject == f"{order.reference}: This job is no longer yours"
    # The page of the job is closed for them now.
    assert str(order.id) not in taken_away.text
    assert "/technician/notifications\n" in taken_away.text


# --- Who does not get one after all -------------------------------------------------------


def _newest(mail: Mail) -> NotificationType:
    """In the app of the customer. The world was made with an older one."""
    return mail.list(mail.customer)[0].type


def test_the_switch(mail: Mail, http: Http) -> None:
    assert http(Role.CUSTOMER, "/me").json()["user"]["emails_enabled"] is True
    for _ in range(2):
        off = http(Role.CUSTOMER, SWITCH, {"enabled": False}, method="PUT")
        assert (off.status_code, off.json()) == (200, {"enabled": False})
    assert http(Role.CUSTOMER, "/me").json()["user"]["emails_enabled"] is False
    assert http(Role.ADMIN, "/me").json()["user"]["emails_enabled"] is True

    mail.at(C.REJECTED)
    mail.work()

    skipped = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (skipped.status, skipped.reason) == (S.SKIPPED, EmailSkip.SWITCHED_OFF)
    assert mail.post.asked == []
    # The app still has it.
    assert _newest(mail) is N.COMPLAINT_NOT_ACCEPTED

    http(Role.CUSTOMER, SWITCH, {"enabled": True}, method="PUT")
    mail.at(C.REJECTED)
    mail.work()
    assert len(mail.post.delivered) == 1


def test_every_role_has_the_switch(http: Http) -> None:
    for role in Role:
        assert http(role, SWITCH, {"enabled": False}, method="PUT").status_code == 200
        assert http(role, "/me").json()["user"]["emails_enabled"] is False


def test_only_allowed_addresses(mail: Mail) -> None:
    mail.allow(mail.address(mail.technician.user_id))
    mail.at(C.REJECTED)
    mail.assigned()
    mail.work()

    assert [one.to for one in mail.post.delivered.values()] == [
        mail.address(mail.technician.user_id)
    ]
    refused = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (refused.status, refused.reason) == (S.SKIPPED, EmailSkip.ADDRESS_NOT_ALLOWED)


def test_example_com_never_gets_one(mail: Mail) -> None:
    address = f"{uuid4().hex}@example.com"
    mail.change(User, mail.world.customer_id, email=address)
    mail.allow(address, everybody=True)

    mail.at(C.REJECTED)
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).reason == EmailSkip.ADDRESS_NOT_ALLOWED
    assert mail.post.asked == []


def test_nothing_is_sent_by_default(
    mail: Mail, session_factory: Factory, db_settings: Settings
) -> None:
    assert db_settings.email_sender is EmailSenderChoice.OFF
    mail.services = Services.build(db_settings, session_factory=session_factory)
    mail.at(C.REJECTED)
    mail.work()
    skipped = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (skipped.status, skipped.reason) == (S.SKIPPED, EmailSkip.SENDER_OFF)
    assert mail.waiting() == []


def _answered(mail: Mail) -> NotificationType:
    complaint_id = mail.at(C.AWAITING_CUSTOMER_INFO)
    mail.intake.answer(mail.question(complaint_id).id)
    return N.QUESTION_ASKED


def _released(mail: Mail) -> NotificationType:
    mail.release(mail.assigned())
    return N.JOB_ASSIGNED


def _started_already(mail: Mail) -> NotificationType:
    mail.started()
    return N.JOB_ASSIGNED


def _disabled(mail: Mail) -> NotificationType:
    mail.at(C.REJECTED)
    mail.change(User, mail.world.customer_id, status=UserStatus.DISABLED)
    return N.COMPLAINT_NOT_ACCEPTED


def _left_the_account(mail: Mail) -> NotificationType:
    mail.at(C.REJECTED)
    with mail.session_factory.begin() as session:
        session.execute(
            update(CustomerAccountMember)
            .where(CustomerAccountMember.user_id == mail.world.customer_id)
            .values(status=MembershipStatus.INACTIVE)
        )
    return N.COMPLAINT_NOT_ACCEPTED


def _not_a_technician(mail: Mail) -> NotificationType:
    mail.assigned()
    with mail.session_factory.begin() as session:
        session.execute(
            update(OrganizationMember)
            .where(OrganizationMember.user_id == mail.world.technician_user_id)
            .values(status=MembershipStatus.INACTIVE)
        )
    return N.JOB_ASSIGNED


def _organization_closed(mail: Mail) -> NotificationType:
    mail.at(C.REJECTED)
    mail.change(Organization, mail.world.organization_id, status=OrganizationStatus.INACTIVE)
    return N.COMPLAINT_NOT_ACCEPTED


@pytest.mark.parametrize(
    ("happens", "reason"),
    [
        (_answered, EmailSkip.OUTDATED),
        (_released, EmailSkip.NO_ACCESS),
        (_started_already, EmailSkip.OUTDATED),
        (_disabled, EmailSkip.NO_ACCESS),
        (_left_the_account, EmailSkip.NO_ACCESS),
        (_not_a_technician, EmailSkip.NO_ACCESS),
        (_organization_closed, EmailSkip.NO_ACCESS),
    ],
)
def test_everything_is_checked_again_before_sending(
    mail: Mail, happens: Callable[[Mail], NotificationType], reason: EmailSkip
) -> None:
    type_ = happens(mail)
    mail.work()

    email = mail.email(type_)
    assert (email.status, email.reason) == (S.SKIPPED, reason)
    # A released technician still hears that the job is gone.
    assert len(mail.post.delivered) == len(mail.emails(N.JOB_TAKEN_AWAY))


def test_a_change_that_is_rolled_back_sends_nothing(
    mail: Mail, monkeypatch: pytest.MonkeyPatch
) -> None:
    complaint_id = mail.at(C.PENDING_ADMIN_REVIEW)
    before = mail.intake.counts()
    written: list[int | None] = []

    def fail(uow: Any) -> None:
        written.append(
            uow._session.scalar(
                select(func.count())
                .select_from(NotificationEmail)
                .where(NotificationEmail.status == S.PENDING)
                .where(NotificationEmail.organization_id == mail.world.organization_id)
            )
        )
        raise RuntimeError("the connection is gone")

    with monkeypatch.context() as patch:
        patch.setattr(SqlUnitOfWork, "commit", fail)
        with pytest.raises(RuntimeError):
            mail.intake.decide(RejectComplaint, complaint_id)

    assert written == [1]
    assert mail.intake.counts() == before
    assert mail.waiting() == []
    mail.work()
    assert mail.post.asked == []


# --- At most once -------------------------------------------------------------------------


def test_repeated_requests_and_events_send_one_email(mail: Mail) -> None:
    complaint_id = mail.at(C.PENDING_ADMIN_REVIEW)
    version, same = mail.intake.review(complaint_id).version, key()
    for _ in range(2):
        mail.intake.decide(RejectComplaint, complaint_id, version=version, key=same)
    (event,) = mail.waiting()

    for _ in range(3):
        mail.send(event)

    email = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (email.status, email.reason, email.provider_message_id) == (S.SENT, None, "provider-1")
    assert (email.claimed_by, email.unclear_since) == (None, None)
    assert len(mail.post.asked) == 1


def test_two_workers_at_once(mail: Mail) -> None:
    """The same event for four workers, and a second event for the same email."""
    mail.at(C.REJECTED)
    email = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    with mail.uow(email_worker(mail.world.organization_id)) as uow:
        ask_for_email(uow, email.id)
        uow.commit()
    first, second = mail.waiting()

    together(*[lambda: mail.send(first)] * 4, *[lambda: mail.send(second)] * 4)

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT
    assert len(mail.post.asked) == len(mail.post.delivered) == 1


def test_the_second_worker_looks_again_when_the_first_one_dies(mail: Mail) -> None:
    mail.at(C.REJECTED)
    (event,) = mail.waiting()

    # While the first one is still talking with the provider.
    mail.post.on_call = lambda: mail.send(event) if len(mail.post.asked) == 1 else None
    mail.post.error = Crash()
    with pytest.raises(Crash):
        mail.send(event)
    mail.post.on_call, mail.post.error = lambda: None, None
    assert len(mail.post.asked) == 1

    mail.age(timedelta(minutes=5))
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT
    assert len(mail.post.delivered) == 1


# --- Errors -------------------------------------------------------------------------------


def test_a_temporary_error_is_tried_again_after_growing_waits(mail: Mail) -> None:
    mail.at(C.REJECTED)
    mail.post.error = ServiceUnavailableError()
    waits: list[timedelta] = []

    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.PENDING
        (event,) = mail.waiting()
        assert event.payload["attempt"] == attempt
        mail.work()
        with mail.session_factory() as session:
            for row in session.scalars(
                select(OutboxEvent).where(OutboxEvent.id.in_([e.id for e in mail.waiting()]))
            ):
                waits.append(row.available_at - row.created_at)
        mail.later()

    failed = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (failed.status, failed.reason) == (S.FAILED, "service_unavailable")
    # It was never sent, and we know it.
    assert failed.unclear_since is None
    assert len(mail.post.asked) == MAX_ATTEMPTS
    assert len(set(mail.post.asked)) == 1
    assert waits[0] >= timedelta(seconds=30)
    assert waits[-1] >= timedelta(minutes=30)
    assert mail.waiting() == []


def test_a_temporary_error_that_passes(mail: Mail) -> None:
    mail.at(C.REJECTED)
    mail.post.error = ServiceUnavailableError()
    mail.work()
    mail.post.error = None
    mail.work()
    assert len(mail.post.asked) == 1  # Not before its time.
    mail.later()
    mail.work()
    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT


def test_a_permanent_error_fails_at_once_and_changes_nothing_in_the_app(mail: Mail) -> None:
    complaint_id = mail.at(C.REJECTED)
    mail.post.error = REFUSED
    mail.work()

    failed = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (failed.status, failed.reason) == (S.FAILED, "validation_error")
    assert mail.waiting() == []
    assert mail.complaint_status(complaint_id) is C.REJECTED
    assert _newest(mail) is N.COMPLAINT_NOT_ACCEPTED


def test_the_provider_says_how_long_to_wait(mail: Mail) -> None:
    mail.at(C.REJECTED)
    mail.post.error = PostponedError(timedelta(minutes=10))

    # More often than it would give up after real failures.
    for _ in range(MAX_ATTEMPTS + 2):
        mail.work()
        (event,) = mail.waiting()
        assert event.payload["attempt"] == 1
        with mail.session_factory() as session:
            row = session.get_one(OutboxEvent, event.id)
            assert row.available_at - row.created_at >= timedelta(minutes=10)
        mail.later()
    mail.post.error = None
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT


def test_no_clear_answer_does_not_send_a_second_email(mail: Mail) -> None:
    mail.at(C.REJECTED)
    mail.post.then = UnclearOutcomeError()
    mail.work()
    waiting = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert waiting.status is S.PENDING
    assert waiting.unclear_since is not None

    mail.later()
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT
    assert len(mail.post.asked) == 2
    assert len(mail.post.delivered) == 1


def test_no_clear_answer_is_not_tried_when_the_key_is_forgotten(mail: Mail) -> None:
    mail.at(C.REJECTED)
    mail.post.then = UnclearOutcomeError()
    mail.work()
    mail.age(timedelta(hours=23, minutes=1))
    mail.work()

    failed = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (failed.status, failed.reason) == (S.FAILED, "no_clear_answer")
    assert len(mail.post.asked) == 1


def test_a_clear_error_after_an_unclear_one_leaves_it_unclear(mail: Mail) -> None:
    mail.at(C.REJECTED)
    mail.post.then = UnclearOutcomeError()
    mail.work()
    since = mail.email(N.COMPLAINT_NOT_ACCEPTED).unclear_since
    mail.post.error = REFUSED
    mail.later()
    mail.work()

    failed = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (failed.status, failed.unclear_since) == (S.FAILED, since)


def test_old_news_is_not_sent(mail: Mail) -> None:
    """For example because no worker was running for days."""
    mail.at(C.REJECTED)
    mail.age(3 * DAY + timedelta(minutes=1))
    mail.work()
    failed = mail.email(N.COMPLAINT_NOT_ACCEPTED)
    assert (failed.status, failed.reason) == (S.FAILED, "waited_too_long")
    assert mail.post.asked == []


def test_no_address_key_or_link_in_logs_events_and_audit(
    mail: Mail, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    mail.refused_job()
    address = mail.address(mail.technician.user_id)
    with mail.session_factory() as session:
        events = session.scalars(
            select(OutboxEvent).where(OutboxEvent.organization_id == mail.world.organization_id)
        )
        audit = session.scalars(
            select(AuditEvent).where(AuditEvent.organization_id == mail.world.organization_id)
        )
        saved = [str(vars(row)) for row in (*events, *audit)]
    logged = [str(vars(record)) for record in caplog.records if record.name.startswith("app.")]
    assert any("email was not sent" in line for line in logged)
    for line in (*saved, *logged):
        assert address not in line
        assert "http://localhost:5173" not in line


# --- Crashes ------------------------------------------------------------------------------


@pytest.mark.parametrize("sent", [False, True], ids=["before sending", "after sending"])
def test_a_crash(mail: Mail, sent: bool) -> None:
    mail.at(C.REJECTED)
    (event,) = mail.waiting()
    if sent:
        mail.post.then = Crash()
    else:
        mail.post.error = Crash()
    with pytest.raises(Crash):
        mail.send(event)
    mail.post.error = None
    # The task was taken from the queue, so nobody would bring it back.
    mail.done(event)
    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).unclear_since is not None
    assert mail.resume() == 0  # Too early: somebody may be working on it.

    mail.age(timedelta(minutes=20))
    assert mail.resume() == 1
    assert mail.resume() == 0  # It has an event now.
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT
    assert len(mail.post.asked) == 2
    assert len(mail.post.delivered) == 1


def test_what_waits_for_its_time_is_not_forgotten(mail: Mail) -> None:
    mail.at(C.REJECTED)
    mail.age(timedelta(hours=1))
    assert mail.resume() == 0  # The dispatcher has not come to it yet.
    mail.work()
    mail.age(timedelta(hours=1))
    assert mail.resume() == 0  # It was sent.


# --- Reminders ----------------------------------------------------------------------------


def test_one_reminder_for_an_open_question(mail: Mail) -> None:
    complaint_id = mail.at(C.AWAITING_CUSTOMER_INFO)
    mail.work()
    mail.asked_ago(complaint_id, 3 * DAY - timedelta(minutes=5))
    assert mail.remind() == 0
    mail.asked_ago(complaint_id, 3 * DAY)

    # In the app for both contacts, and by email for the one who reported it.
    assert mail.remind() == 2
    assert len(mail.emails(N.QUESTION_REMINDER)) == 1
    mail.work()
    last = list(mail.post.delivered.values())[-1]
    assert last.to == mail.address(mail.customer.user_id)
    assert "We still need an answer from you" in last.text

    mail.asked_ago(complaint_id, 30 * DAY)
    assert mail.remind() == 0
    assert mail.question(complaint_id).reminder_count == 1


def test_no_reminder_after_the_answer(mail: Mail) -> None:
    answered = mail.at(C.AWAITING_CUSTOMER_INFO)
    mail.asked_ago(answered, 4 * DAY)
    mail.intake.answer(mail.question(answered).id)
    confirmed = mail.finished()
    mail.asked_ago(confirmed, 4 * DAY)
    mail.confirm(confirmed)

    assert mail.remind() == 0


def test_an_answer_before_the_reminder_goes_out(mail: Mail) -> None:
    complaint_id = mail.at(C.AWAITING_CUSTOMER_INFO)
    mail.work()
    mail.asked_ago(complaint_id, 4 * DAY)
    mail.remind()
    mail.intake.answer(mail.question(complaint_id).id)
    mail.work()

    email = mail.email(N.QUESTION_REMINDER)
    assert (email.status, email.reason) == (S.SKIPPED, EmailSkip.OUTDATED)
    assert len(mail.post.delivered) == 1


def test_two_schedulers_at_once_remind_once(mail: Mail) -> None:
    complaint_id = mail.at(C.AWAITING_CUSTOMER_INFO)
    mail.asked_ago(complaint_id, 4 * DAY)

    def remind() -> None:
        SendReminders(SqlQuestionDirectory(mail.session_factory), mail.uow).execute()

    together(*[remind] * 3)

    assert len(mail.rows(N.QUESTION_REMINDER)) == 2
    assert mail.question(complaint_id).reminder_count == 1


def test_is_it_fixed_says_when_the_complaint_closes(mail: Mail, http: Http) -> None:
    mail.change(
        Organization,
        mail.world.organization_id,
        settings={"confirmation_reminder_days": 5},
        # There the day is one later than in UTC.
        time_zone="Pacific/Auckland",
    )
    complaint_id = mail.finished()
    mail.work()
    mail.asked_ago(complaint_id, 4 * DAY)
    assert mail.remind() == 0
    mail.asked_ago(complaint_id, 5 * DAY)
    due_at = datetime(2126, 5, 31, 18, tzinfo=UTC)
    mail.change(InformationRequest, mail.question(complaint_id).id, due_at=due_at)

    assert mail.remind() == 2
    mail.work()

    text = list(mail.post.delivered.values())[-1].text
    assert "otherwise we close your complaint on 1 June 2126." in text
    newest, *others = http(Role.CUSTOMER, "/notifications").json()["items"]
    assert newest["type"] == N.CONFIRMATION_REMINDER
    assert datetime.fromisoformat(newest["closes_at"]) == due_at
    assert all(row["closes_at"] is None for row in others)


def test_no_reminder_when_the_complaint_closes_anyway(mail: Mail) -> None:
    complaint_id = mail.finished()
    mail.asked_ago(complaint_id, 8 * DAY)
    assert mail.remind() == 0


def test_technicians_are_not_reminded(mail: Mail) -> None:
    complaint_id = mail.reported(INCOMPLETE)
    mail.asked_ago(complaint_id, 10 * DAY)
    assert mail.remind() == 0


# --- For admins ---------------------------------------------------------------------------


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def _again(email_id: UUID) -> str:
    return f"/admin/emails/{email_id}/send-again"


def test_admins_see_what_failed_and_send_it_again(mail: Mail, http: Http) -> None:
    email_id = mail.refused_job()
    address = mail.address(mail.technician.user_id)

    answer = http(Role.ADMIN, FAILED)
    (shown,) = answer.json()["items"]
    assert set(shown) == {
        "email_id",
        "type",
        "recipient_name",
        "recipient_role",
        "complaint_id",
        "complaint_reference",
        "failed_at",
        "problem",
    }
    assert (shown["email_id"], shown["type"], shown["problem"]) == (
        str(email_id),
        "job_assigned",
        "refused",
    )
    assert address not in answer.text
    issues = http(Role.ADMIN, "/admin/setup/status").json()["issues"]
    assert [(i["count"], i["screen"]) for i in issues if i["code"] == "EMAIL_FAILED"] == [
        (1, "emails")
    ]

    same = key()
    for _ in range(2):
        asked = http(Role.ADMIN, _again(email_id), {}, key=same)
        assert (asked.status_code, asked.json()) == (202, {"email_id": str(email_id)})
    assert http(Role.ADMIN, FAILED).json()["items"] == []
    assert len(mail.waiting()) == 1
    mail.work()

    assert mail.email(N.JOB_ASSIGNED).status is S.SENT
    # The provider had refused the old key, so it is a new one.
    first, second = mail.post.asked[-2:]
    assert first != second
    assert error_code(http(Role.ADMIN, _again(email_id), {})) == (409, "EMAIL_NOT_FAILED")


def test_send_again_makes_no_second_email_of_an_unclear_one(mail: Mail, http: Http) -> None:
    mail.at(C.REJECTED)
    mail.post.then = UnclearOutcomeError()
    mail.work()
    mail.post.error = REFUSED
    mail.later()
    mail.work()
    mail.post.error = None
    (shown,) = http(Role.ADMIN, FAILED).json()["items"]
    assert shown["problem"] == "unclear"

    assert http(Role.ADMIN, _again(shown["email_id"]), {}).status_code == 202
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT
    assert len(mail.post.delivered) == 1


def test_send_again_works_when_the_text_has_changed(mail: Mail, http: Http) -> None:
    """After an update of the app, the provider refuses the old key with the new text."""
    mail.at(C.REJECTED)
    mail.post.then = UnclearOutcomeError()
    mail.work()
    mail.post.error = EmailRefusedError(details={"error_class": KEY_OF_ANOTHER_TEXT})
    mail.later()
    mail.work()
    mail.post.error = None
    (shown,) = http(Role.ADMIN, FAILED).json()["items"]
    assert shown["problem"] == "unclear"

    assert http(Role.ADMIN, _again(shown["email_id"]), {}).status_code == 202
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT
    assert mail.post.asked[0] == mail.post.asked[1] != mail.post.asked[2]


def test_send_again_after_a_day_uses_a_new_key(mail: Mail, http: Http) -> None:
    """Then only an admin can decide: the first one may have arrived."""
    mail.at(C.REJECTED)
    mail.post.then = UnclearOutcomeError()
    mail.work()
    mail.age(DAY)
    mail.work()
    email_id = mail.email(N.COMPLAINT_NOT_ACCEPTED).id

    http(Role.ADMIN, _again(email_id), {})
    mail.work()

    assert mail.email(N.COMPLAINT_NOT_ACCEPTED).status is S.SENT
    assert len(mail.post.delivered) == 2


def test_send_again_checks_everything_again(mail: Mail, http: Http) -> None:
    email_id = mail.refused_job()
    asked = len(mail.post.asked)
    (complaint,) = {row.complaint_id for row in mail.rows(N.JOB_ASSIGNED)}
    mail.release(complaint)

    http(Role.ADMIN, _again(email_id), {})
    mail.work()

    assert mail.email(N.JOB_ASSIGNED).reason == EmailSkip.NO_ACCESS
    assert len(mail.post.asked) == asked + 1  # Only that the job is gone.


def test_only_admins_of_the_organization(
    mail: Mail, http: Http, signed_in_app: FastAPI, org_b: World
) -> None:
    email_id = mail.refused_job()

    for role in (Role.CUSTOMER, Role.TECHNICIAN):
        assert http(role, FAILED).status_code == 403
        assert http(role, _again(email_id), {}).status_code == 403
    elsewhere = Http(signed_in_app, org_b)
    assert elsewhere(Role.ADMIN, FAILED).json()["items"] == []
    assert elsewhere(Role.ADMIN, _again(email_id), {}).status_code == 404

    assert mail.email(N.JOB_ASSIGNED).status is S.FAILED


def test_pages_of_failed_emails(mail: Mail, http: Http) -> None:
    for _ in range(3):
        mail.at(C.REJECTED)
    mail.post.error = REFUSED
    mail.work()
    # All at the same moment, which must not matter.
    with mail.session_factory.begin() as session:
        session.execute(
            update(NotificationEmail)
            .where(NotificationEmail.organization_id == mail.world.organization_id)
            .values(updated_at=datetime.now(UTC))
        )

    first = http(Role.ADMIN, f"{FAILED}?limit=2").json()
    second = http(Role.ADMIN, f"{FAILED}?limit=2&cursor={first['next_cursor']}").json()

    seen = [row["email_id"] for row in (*first["items"], *second["items"])]
    assert sorted(seen) == sorted(str(one.id) for one in mail.emails())
    assert second["next_cursor"] is None
