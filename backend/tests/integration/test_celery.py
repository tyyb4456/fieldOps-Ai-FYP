"""The way through a real Redis: event, message, worker, result."""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import redis
from celery import Celery
from celery.contrib.testing.worker import start_worker
from sqlalchemy.orm import Session, sessionmaker

from app.application.imports.manage import CommitImport, CreateImport, GetImport, UploadedFile
from app.application.invitations.events import SEND_EVENT
from app.application.permissions import Permission
from app.common.types import OutboxStatus
from app.config import Settings
from app.domain.organizations.enums import InvitationStatus, Role
from app.domain.setup.imports import ImportStatus, ImportType
from app.infrastructure.database.models import ImportJob, OutboxEvent, UserInvitation
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.outbox.dispatcher import DispatchCounts, OutboxDispatcher
from app.infrastructure.storage.local import LocalFileStorage
from app.workers.celery_app import app, build_celery
from app.workers.jobs import EVENT_JOBS, REGULAR_JOBS, Envelope, Queue, Services, sign_task
from app.workers.publisher import BROKER_WAIT, celery_handlers
from tests.integration.signin import FakeClerk, invite
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


@dataclass
class Line:
    """One organization, its dispatcher, and a queue that nobody else uses."""

    app: Celery
    session_factory: Factory
    world: World
    clerk: FakeClerk

    def dispatch(self, other: Celery | None = None) -> DispatchCounts:
        # Only the jobs: the workflow's queue has tests of its own (test_workflow_celery.py).
        handlers = celery_handlers(other or self.app, workflow_events=frozenset())
        return OutboxDispatcher(
            self.session_factory, handlers, self.world.organization_id
        ).run_once()

    def event(self, invitation_id: UUID) -> UUID:
        with self.session_factory.begin() as session:
            row = OutboxEvent(
                organization_id=self.world.organization_id,
                event_type=SEND_EVENT,
                aggregate_type="user_invitation",
                aggregate_id=invitation_id,
                payload={"invitation_id": str(invitation_id), "attempt": 1},
            )
            session.add(row)
            session.flush()
            return row.id

    def waiting_invitation(self) -> UUID:
        return invite(
            self.session_factory, self.world, Role.ADMIN, status=InvitationStatus.PENDING_SEND
        ).invitation_id

    def status(self, invitation_id: UUID) -> InvitationStatus:
        with self.session_factory() as session:
            return session.get_one(UserInvitation, invitation_id).status

    def saved_event(self, event_id: UUID) -> OutboxEvent:
        with self.session_factory() as session:
            return session.get_one(OutboxEvent, event_id)


def _wait_for(check: Callable[[], bool]) -> None:
    end = time.monotonic() + 30
    while not check():
        assert time.monotonic() < end, "the worker did not do it in time"
        time.sleep(0.1)


@pytest.fixture
def line(
    session_factory: Factory, org_a: World, clerk: FakeClerk, db_settings: Settings
) -> Iterator[Line]:
    # The real Redis, but with names of its own, so a worker of the developer sees nothing.
    url = Settings(_env_file=None).redis_url
    services = Services.build(db_settings, session_factory=session_factory, provider=clerk)
    mine = build_celery(db_settings.model_copy(update={"redis_url": url}), lambda: services)
    prefix = f"test-{uuid4().hex}:"
    mine.conf.broker_transport_options = {
        **mine.conf.broker_transport_options,
        "global_keyprefix": prefix,
    }
    yield Line(mine, session_factory, org_a, clerk)
    mine.close()
    with redis.Redis.from_url(url.get_secret_value()) as client:
        for name in client.scan_iter(f"{prefix}*"):
            client.delete(name)


def _worker(line: Line) -> Any:
    return start_worker(line.app, pool="solo", perform_ping_check=False, shutdown_timeout=30)


def test_an_event_travels_through_redis_to_the_worker(line: Line) -> None:
    invitation_id = line.waiting_invitation()
    event_id = line.event(invitation_id)

    assert line.dispatch().dispatched == 1
    assert line.saved_event(event_id).status is OutboxStatus.DISPATCHED
    # It waits in the queue until there is a worker.
    assert line.status(invitation_id) is InvitationStatus.PENDING_SEND

    with _worker(line):
        _wait_for(lambda: line.status(invitation_id) is InvitationStatus.SENT)
    assert len(line.clerk.sent) == 1


def test_an_import_is_checked_and_applied_by_the_worker(line: Line, db_settings: Settings) -> None:
    uow = unit_of_work_factory(line.session_factory)
    admin = replace(line.world.person(Role.ADMIN), permissions=frozenset(Permission))
    import_id = CreateImport(uow, LocalFileStorage(db_settings.storage_folder)).execute(
        admin,
        ImportType.SKILLS,
        UploadedFile(name="skills.csv", content_type="text/csv", content=b"code,name\nBELT,Belts"),
        idempotency_key=uuid4().hex,
    )

    def status() -> ImportStatus:
        with line.session_factory() as session:
            return session.get_one(ImportJob, import_id).status

    line.dispatch()
    with _worker(line):
        _wait_for(lambda: status() is ImportStatus.VALIDATED)
        version = GetImport(uow).execute(admin, import_id).record.version
        CommitImport(uow).execute(
            admin, import_id, expected_version=version, idempotency_key=uuid4().hex
        )
        line.dispatch()
        _wait_for(lambda: status() is ImportStatus.COMPLETED)


def test_a_message_that_is_delivered_again_sends_nothing(line: Line) -> None:
    first, last = line.waiting_invitation(), line.waiting_invitation()
    event_id = line.event(first)
    line.dispatch()
    job = EVENT_JOBS[SEND_EVENT]
    copy = Envelope(
        event_id=event_id,
        organization_id=line.world.organization_id,
        record_id=first,
        attempt=1,
    )
    for _ in range(2):
        line.app.send_task(job.name, args=[copy.to_message()], queue=job.queue.value)
    line.event(last)
    line.dispatch()

    with _worker(line):
        # The queue keeps its order, so the copies are done when this one is.
        _wait_for(lambda: line.status(last) is InvitationStatus.SENT)

    assert line.status(first) is InvitationStatus.SENT
    assert len(line.clerk.sent) == 2


def test_without_redis_the_event_waits_in_the_database(line: Line, db_settings: Settings) -> None:
    invitation_id = line.waiting_invitation()
    event_id = line.event(invitation_id)

    counts = line.dispatch(build_celery(db_settings))  # Nobody listens at this address.

    assert (counts.postponed, counts.failed) == (1, 0)
    event = line.saved_event(event_id)
    assert (event.status, event.attempt_count) == (OutboxStatus.PENDING, 0)
    with line.session_factory.begin() as session:
        session.get_one(OutboxEvent, event_id).available_at -= BROKER_WAIT

    assert line.dispatch().dispatched == 1
    with _worker(line):
        _wait_for(lambda: line.status(invitation_id) is InvitationStatus.SENT)


def test_the_regular_jobs_run_in_the_worker(line: Line) -> None:
    unused = invite(
        line.session_factory, line.world, expires_in=timedelta(seconds=-1)
    ).invitation_id
    forgotten = line.waiting_invitation()
    with line.session_factory.begin() as session:
        long_ago = datetime.now(UTC) - timedelta(hours=1)
        session.get_one(UserInvitation, forgotten).updated_at = long_ago

    with _worker(line):
        for entry in line.app.conf.beat_schedule.values():
            line.app.send_task(entry["task"], **entry["options"])
        _wait_for(lambda: line.status(unused) is InvitationStatus.EXPIRED)

        def asked_again() -> bool:
            return line.dispatch().dispatched == 1

        _wait_for(asked_again)
        _wait_for(lambda: line.status(forgotten) is InvitationStatus.SENT)


def test_every_job_is_a_task_on_a_queue_that_exists(line: Line) -> None:
    names = {job.name for job in EVENT_JOBS.values()} | {job.name for job in REGULAR_JOBS}

    assert names <= set(line.app.tasks)
    # The application of the command line has tasks of its own, with the settings of the developer.
    assert all(line.app.tasks[name] is not app.tasks[name] for name in names)
    assert all(line.app.tasks[name].run is not app.tasks[name].run for name in names)
    # And one a minute for each queue, as a sign of life of its worker.
    assert {entry["task"] for entry in line.app.conf.beat_schedule.values()} == {
        *(job.name for job in REGULAR_JOBS),
        *(sign_task(queue) for queue in Queue),
    }
    # A worker without ``-Q`` leaves the workflow and the documents to workers of their own.
    assert set(line.app.conf.task_queues) == {"general", "notifications"}
    assert {job.queue for job in EVENT_JOBS.values()} <= set(Queue)
    # A message must not come back while its task still runs.
    options = line.app.conf.broker_transport_options
    assert options["visibility_timeout"] > line.app.conf.task_time_limit
