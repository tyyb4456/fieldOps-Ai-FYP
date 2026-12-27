"""Scenario 15: emails, with real processes (ADR 0015, Part E).

A worker dies while it sends, the provider does not answer or is down, and Redis is away. Each
time the change is saved at once, and the person gets one email. Only the provider is a
stand-in (``PostOffice``).
"""

import json
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.application.notifications.email_events import EMAIL_EVENT
from app.application.notifications.email_failures import ListFailedEmails, SendEmailAgain
from app.application.paging import Page
from app.application.reviews.complaint_decisions import RejectComplaint
from app.application.reviews.report_decisions import AcceptReport
from app.common.types import OutboxStatus
from app.domain.complaints.enums import ComplaintStatus
from app.domain.notifications.emails import SERVICE_UNAVAILABLE
from app.domain.notifications.enums import EmailStatus, NotificationType
from app.infrastructure.database.models import (
    Notification,
    NotificationEmail,
    OutboxEvent,
    User,
)
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.workers.celery_app import build_celery
from app.workers.jobs import Queue
from app.workers.publisher import celery_handlers
from tests.integration.proof.conftest import REDIS_URL, WINDOWS, Proof, S
from tests.integration.proof.faults import WORKER_EXIT_CODE
from tests.integration.proof.post_office import PostOffice
from tests.integration.proof.proxy import TcpProxy
from tests.integration.test_intake import key

pytestmark = pytest.mark.proof
N = NotificationType
C = ComplaintStatus
FAULTS = {"before": "exit_before_sending", "after": "exit_after_sending"}


class Emails:
    def __init__(self, proof: Proof, post: PostOffice) -> None:
        self.proof = proof
        self.post = post
        self.world = proof.world
        self.work = proof.work

    def worker(self, pool: str = "solo", queues: str = "notifications", **env: str) -> Any:
        people = (self.work.customer.user_id, self.work.technician.user_id)
        with self.proof.factory() as session:
            allowed = [session.get_one(User, one).email for one in people]
        return self.proof.worker(
            pool,
            queues,
            PROOF_POST_URL=self.post.url,
            EMAIL_ONLY_TO=json.dumps(allowed),
            **env,
        )

    def refused(self) -> UUID:
        """A complaint that was not accepted, so its customer gets an email."""
        complaint_id = self.work.intake.create(confirm_not_duplicate=True).complaint_id
        self.work.intake.decide(RejectComplaint, complaint_id)
        return complaint_id

    def email(self, complaint_id: UUID, type_: N = N.COMPLAINT_NOT_ACCEPTED) -> NotificationEmail:
        with self.proof.factory() as session:
            return session.scalars(
                select(NotificationEmail)
                .join(Notification, Notification.id == NotificationEmail.notification_id)
                .where(Notification.complaint_id == complaint_id, Notification.type == type_)
            ).one()

    def becomes(
        self, complaint_id: UUID, status: EmailStatus, type_: N = N.COMPLAINT_NOT_ACCEPTED
    ) -> NotificationEmail:
        def check() -> NotificationEmail | None:
            email = self.email(complaint_id, type_)
            return email if email.status is status else None

        return self.proof.wait_until(check, f"the email about {type_} is {status}", 90)

    def next_attempt(self, email_id: UUID) -> datetime | None:
        """When the event of the next attempt is due, if there is one for later."""
        with self.proof.factory() as session:
            return session.scalar(
                select(OutboxEvent.available_at).where(
                    OutboxEvent.aggregate_id == email_id,
                    OutboxEvent.status == OutboxStatus.PENDING,
                    OutboxEvent.available_at > func.now(),
                )
            )

    def later(self, time: timedelta) -> None:
        """As if so much time had passed for the emails of this organization."""
        organization_id = self.world.organization_id
        with self.proof.factory.begin() as session:
            session.execute(
                update(NotificationEmail)
                .where(NotificationEmail.organization_id == organization_id)
                .values(
                    updated_at=NotificationEmail.updated_at - time,
                    claimed_until=NotificationEmail.claimed_until - time,
                    unclear_since=NotificationEmail.unclear_since - time,
                )
            )
            session.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.organization_id == organization_id,
                    OutboxEvent.event_type == EMAIL_EVENT,
                )
                .values(
                    available_at=OutboxEvent.available_at - time,
                    dispatched_at=OutboxEvent.dispatched_at - time,
                )
            )


@pytest.fixture
def emails(proof: Proof) -> Iterator[Emails]:
    post = PostOffice()
    try:
        yield Emails(proof, post)
    finally:
        # The workers first: one of them can wait for an answer.
        proof.kill_all()
        post.close()


@pytest.mark.skipif(WINDOWS, reason="idle workers on Windows never give messages back")
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_worker_dies_and_the_message_comes_back(
    emails: Emails, proof: Proof, pool: str, when: str
) -> None:
    proof.dispatcher()
    first = emails.worker(pool, PROOF_FAULT=FAULTS[when])
    complaint_id = emails.refused()
    if pool == "solo":
        first.wait(timeout=60)
        assert first.returncode == WORKER_EXIT_CODE
        emails.worker(pool)
    # With prefork only the child dies, and its parent gives the message back at once.

    # Nobody knows yet that the first worker is dead, so the second one looks again later.
    email_id = emails.email(complaint_id).id
    proof.wait_until(lambda: emails.next_attempt(email_id), "somebody looks again", 90)
    email = emails.email(complaint_id)
    assert email.status is EmailStatus.PENDING
    assert email.unclear_since is not None
    assert len(emails.post.asked) == (when == "after")
    emails.later(timedelta(minutes=3))

    emails.becomes(complaint_id, EmailStatus.SENT)
    # One that had accepted it was asked twice, with one key.
    assert len(emails.post.asked) == (2 if when == "after" else 1)
    assert len(set(emails.post.asked)) == len(emails.post.delivered) == 1


@pytest.mark.parametrize("when", ["before", "after"])
def test_the_regular_job_finds_the_email_of_a_dead_worker(
    emails: Emails, proof: Proof, when: str
) -> None:
    proof.dispatcher()
    # Redis would give the message back only after an hour.
    hour = {"PROOF_VISIBILITY_TIMEOUT": "3600"}
    first = emails.worker(PROOF_FAULT=FAULTS[when], **hour)
    complaint_id = emails.refused()
    first.wait(timeout=60)
    assert first.returncode == WORKER_EXIT_CODE
    emails.worker(queues="notifications,general", **hour)

    emails.later(timedelta(minutes=20))
    # Beat sends the same message every ten minutes.
    proof.client.send_task("general.resume_emails", queue=Queue.GENERAL.value)

    emails.becomes(complaint_id, EmailStatus.SENT)
    assert len(emails.post.asked) == (2 if when == "after" else 1)
    assert len(set(emails.post.asked)) == len(emails.post.delivered) == 1


def test_a_provider_that_never_answers_gets_the_same_key_again(
    emails: Emails, proof: Proof
) -> None:
    proof.dispatcher()
    emails.worker()
    emails.post.keep_silent_once = True

    complaint_id = emails.refused()

    # The worker gives up after some seconds, and cannot know that the email went out.
    email_id = emails.email(complaint_id).id
    proof.wait_until(lambda: emails.next_attempt(email_id), "another attempt is planned", 60)
    assert emails.email(complaint_id).unclear_since is not None
    assert len(emails.post.delivered) == 1
    emails.later(timedelta(minutes=1))

    emails.becomes(complaint_id, EmailStatus.SENT)
    assert len(emails.post.asked) == 2
    assert len(emails.post.delivered) == 1


def test_a_provider_that_is_down_stops_nobody(emails: Emails, proof: Proof) -> None:
    """The complaint goes on. An admin finds the failed email, and sends it again."""
    work = proof.work
    proof.dispatcher()
    proof.worker()
    emails.worker()
    emails.post.close()

    complaint_id = proof.created()
    proof.approve(complaint_id)
    proof.waits_for_assignment(complaint_id)
    work.assign(complaint_id)
    work.start(complaint_id)
    work.submit(complaint_id)
    proof.wait_until(
        lambda: (
            (run := proof.run(complaint_id)) is not None
            and run.current_stage == "completion_review"
            and run.execution_status is S.WAITING_FOR_HUMAN
        ),
        "the report waits for the admin",
    )
    work.decide(AcceptReport, complaint_id)
    proof.wait_until(
        lambda: work.intake.row(complaint_id).status is C.AWAITING_CUSTOMER_CONFIRMATION,
        "the customer is asked",
    )

    def failed() -> bool:
        emails.later(timedelta(hours=1))  # The waits between the attempts.
        return emails.email(complaint_id, N.WORK_FINISHED).status is EmailStatus.FAILED

    proof.wait_until(failed, "nobody tries it any more", 90)
    # The technician had started long ago, so this one was not worth sending any more.
    assert emails.email(complaint_id, N.JOB_ASSIGNED).status is EmailStatus.SKIPPED
    (found,) = ListFailedEmails(work.uow).execute(work.admin, Page(limit=10))
    assert (found.complaint_id, found.type, found.error_class) == (
        complaint_id,
        N.WORK_FINISHED,
        SERVICE_UNAVAILABLE,
    )
    assert emails.post.asked == []

    emails.post.open()
    SendEmailAgain(work.uow).execute(work.admin, found.id, idempotency_key=key())

    emails.becomes(complaint_id, EmailStatus.SENT, N.WORK_FINISHED)
    assert ListFailedEmails(work.uow).execute(work.admin, Page(limit=10)) == []
    (sent,) = emails.post.delivered.values()
    assert sent["subject"].endswith("Is it fixed?")


def test_without_redis_the_change_is_saved_and_the_email_goes_out_later(
    emails: Emails, proof: Proof
) -> None:
    url = urlsplit(REDIS_URL)
    proxy = TcpProxy(url.hostname or "localhost", url.port or 6379)
    app = build_celery(
        proof.settings.model_copy(
            update={"redis_url": SecretStr(f"redis://127.0.0.1:{proxy.port}{url.path}")}
        )
    )
    app.conf.broker_transport_options = {
        **app.conf.broker_transport_options,
        "global_keyprefix": proof.prefix,
    }
    dispatcher = OutboxDispatcher(
        proof.factory,
        {EMAIL_EVENT: celery_handlers(app)[EMAIL_EVENT]},
        proof.world.organization_id,
    )
    emails.worker()
    try:
        proxy.cut()
        started = time.monotonic()
        complaint_id = emails.refused()
        assert time.monotonic() - started < 4
        # The change and the message in the app are there at once.
        assert proof.work.intake.row(complaint_id).status is C.REJECTED
        assert emails.email(complaint_id).status is EmailStatus.PENDING
        assert dispatcher.run_once().postponed == 1

        proxy.restore()
        emails.later(timedelta(minutes=1))
        proof.wait_until(lambda: dispatcher.run_once().dispatched == 1, "sent after Redis")

        emails.becomes(complaint_id, EmailStatus.SENT)
        assert len(emails.post.asked) == len(emails.post.delivered) == 1
    finally:
        app.close()
        proxy.close()
