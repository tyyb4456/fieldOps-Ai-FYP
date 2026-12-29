"""What the state asks the database (ADR 0016). The limits are in ``unit/test_background_state``.

It looks at all organizations, so these tests have a database of their own.
"""

import json
import logging
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from threading import Thread
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.background_state import AlertCode, Facts, Level, Work, alerts
from app.commands.__main__ import run
from app.common.exceptions import ServiceUnavailableError
from app.common.types import OutboxStatus, TaskFailureStatus
from app.config import AppEnv, EmailSenderChoice, MalwareScanner, Settings
from app.domain.evidence.enums import EvidenceStatus
from app.domain.knowledge.documents import JobStatus
from app.domain.notifications.emails import AFTER_RESTORE
from app.domain.notifications.enums import EmailStatus
from app.domain.organizations.enums import InvitationStatus
from app.domain.setup.imports import ImportProblem, ImportStatus
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.background_state import disks, look
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import (
    ApiMinute,
    BackgroundSign,
    Erasure,
    EvidenceItem,
    ImportJob,
    IngestionJob,
    NotificationEmail,
    OutboxEvent,
    RetentionDay,
    RetentionSwitch,
    TaskFailure,
    UserInvitation,
    WorkflowLease,
    WorkflowRun,
)
from app.infrastructure.execution.failures import record_task_failure
from app.infrastructure.execution.recovery import reconcile_workflows, sweep_stalled_workflows
from app.infrastructure.execution.signs import (
    BEAT,
    DISPATCHER,
    SCANNER,
    Signs,
    job_sign,
    queue_sign,
)
from app.infrastructure.observability.api_minutes import Counted, CountWriter, RequestCounts
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.main import create_app
from app.workers.beat import SigningScheduler
from app.workers.celery_app import build_celery
from app.workers.jobs import REGULAR_JOBS, Queue, Services, sign_task
from app.workers.publisher import WITHOUT_RECEIVER, celery_handlers
from app.workers.watched import expected_work
from tests.clamav import Script, fake_clamav
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.world import World, build_world
from tests.server.package import certificates

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
C = AlertCode


def _ago(age: timedelta) -> datetime:
    return datetime.now(UTC) - age


@dataclass
class State:
    settings: Settings
    factory: Factory
    world: World

    def look(self) -> Facts:
        # Redis has its own test: without it, the state says nothing about what hangs.
        # And the disk of the computer that runs the tests is nobody's problem here.
        return replace(look(self.settings, expected_work()), redis=True, disks={})

    def alerts(self) -> dict[tuple[AlertCode, str], Level]:
        return {(one.code, one.about): one.level for one in alerts(self.look())}

    def set(self, record: Any, **values: Any) -> None:
        with self.factory.begin() as session:
            session.execute(
                update(record).where(record.id == self.world.ids[record]).values(**values)
            )

    def event(
        self, kind: str, record: Any, *, planned_in: timedelta = -HOUR, **values: Any
    ) -> None:
        with self.factory.begin() as session:
            session.add(
                OutboxEvent(
                    organization_id=self.world.organization_id,
                    event_type="EmailRequested",
                    aggregate_type=kind,
                    aggregate_id=self.world.ids[record],
                    payload={},
                    available_at=datetime.now(UTC) + planned_in,
                    due_at=values.pop("due_at", datetime.now(UTC) + planned_in),
                    **values,
                )
            )

    def everybody_is_alive(self) -> None:
        signs = Signs(self.factory)
        for name in (DISPATCHER, BEAT, *(queue_sign(queue) for queue in Queue)):
            signs.give(name)
        signs.give(SCANNER, value=0)
        for job in REGULAR_JOBS:
            signs.good_run(job.name)
        CountWriter(self.settings, RequestCounts()).write()


@pytest.fixture(scope="module")
def own() -> Iterator[tuple[Settings, Factory]]:
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        settings = Settings(
            app_env=AppEnv.TEST,
            database_url=SecretStr(url),
            redis_url=SecretStr("redis://localhost:1/0"),
            malware_scanner=MalwareScanner.CLAMAV,
            email_sender=EmailSenderChoice.RESEND,
            resend_api_key=SecretStr("made-up"),
            email_from="FieldOps <hello@fieldops.test>",
            _env_file=None,
        )
        engine = build_engine(settings)
        yield settings, build_session_factory(engine)
        engine.dispose()


# One record of each kind that is done.
DONE: dict[Any, dict[str, Any]] = {
    NotificationEmail: {"status": EmailStatus.SENT, "sent_at": func.now(), "reason": None},
    WorkflowRun: {
        "execution_status": WorkflowExecutionStatus.CANCELLED,
        "finished_at": func.now(),
        "recover_count": 0,
    },
    WorkflowLease: {"owner": None, "lease_until": None},
    EvidenceItem: {"status": EvidenceStatus.AVAILABLE},
    UserInvitation: {"status": InvitationStatus.REVOKED, "accepted_at": None},
    ImportJob: {"status": ImportStatus.CANCELLED, "ended_at": func.now(), "problem": None},
    IngestionJob: {
        "status": JobStatus.SUCCEEDED,
        "ended_at": func.now(),
        "problem": None,
        "stage": "virus_scan",
    },
    Erasure: {"finished_at": func.now(), "provider_done_at": func.now()},
}


@pytest.fixture(scope="module")
def own_world(own: tuple[Settings, Factory]) -> World:
    return build_world(own[1])


@pytest.fixture
def state(own: tuple[Settings, Factory], own_world: World) -> State:
    """Everything works, and nothing is left to do."""
    settings, factory = own
    with factory.begin() as session:
        for record in (
            *(OutboxEvent, TaskFailure, BackgroundSign, RetentionDay, RetentionSwitch, ApiMinute),
        ):
            session.execute(delete(record))
        for record, values in DONE.items():
            session.execute(update(record).values(**values))
    state = State(settings, factory, own_world)
    state.everybody_is_alive()
    return state


def test_when_nothing_is_wrong_it_is_quiet(state: State) -> None:
    assert state.alerts() == {}
    facts = state.look()
    assert facts.dispatcher is not None and facts.dispatcher < MINUTE
    assert facts.signatures_days == 0


# --- Events -------------------------------------------------------------------------------


def test_an_event_is_as_old_as_the_time_when_it_was_due(state: State) -> None:
    # A planned one is no alarm.
    state.event("x", NotificationEmail, planned_in=HOUR)
    assert state.alerts() == {}
    # The dispatcher tries it again and again, and each try moves its next one.
    state.event("x", NotificationEmail, planned_in=timedelta(seconds=9), due_at=_ago(4 * MINUTE))
    assert state.alerts() == {}
    with state.factory.begin() as session:
        session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.due_at < func.now())
            .values(due_at=_ago(6 * MINUTE))
        )
    assert state.alerts() == {(C.EVENTS_WAIT, ""): Level.WARNING}
    with state.factory.begin() as session:
        session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.due_at < func.now())
            .values(status=OutboxStatus.DISPATCHED, dispatched_at=func.now())
        )
    assert state.alerts() == {}


def test_a_postponed_event_keeps_its_age(state: State) -> None:
    """Redis is away for the dispatcher: the event waits for its next try, and is old."""
    state.event("x", NotificationEmail)
    app = build_celery(state.settings)

    counts = OutboxDispatcher(state.factory, celery_handlers(app)).run_once()

    assert counts.postponed == 1
    events = state.look().events
    assert events is not None and events.oldest >= HOUR


def test_an_event_without_a_receiver_does_not_wait(state: State) -> None:
    for name in WITHOUT_RECEIVER:
        state.event("x", NotificationEmail)
        with state.factory.begin() as session:
            session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.event_type == "EmailRequested")
                .values(event_type=name)
            )

    counts = OutboxDispatcher(
        state.factory, celery_handlers(build_celery(state.settings))
    ).run_once()

    assert counts.dispatched == len(WITHOUT_RECEIVER)
    assert state.look().events is None


# --- Workflows ----------------------------------------------------------------------------


def _stalled(state: State, age: timedelta) -> None:
    state.set(
        WorkflowRun,
        execution_status=WorkflowExecutionStatus.RUNNING,
        graph_version="lifecycle-1",
        finished_at=None,
        recover_count=0,
        updated_at=_ago(age),
    )


def test_a_stalled_run_until_it_is_given_up(state: State) -> None:
    _stalled(state, 9 * MINUTE)
    assert state.alerts() == {}
    _stalled(state, 11 * MINUTE)
    assert state.alerts() == {(C.WORKFLOW_STALLED, ""): Level.WARNING}

    # The reconciler tries, and that alone makes it no younger.
    assert reconcile_workflows(state.factory, stall_seconds=300, recover_limit=3) == 1
    with state.factory.begin() as session:
        session.execute(delete(OutboxEvent))
    state.set(WorkflowRun, recover_count=3)
    assert state.alerts() == {(C.WORKFLOW_STALLED, ""): Level.WARNING}

    state.set(WorkflowRun, updated_at=_ago(HOUR))
    assert sweep_stalled_workflows(state.factory, stall_seconds=600, recover_limit=3) == 1
    assert state.alerts() == {(C.WORKFLOW_GIVEN_UP, ""): Level.CRITICAL}

    # Somebody has decided about it.
    with state.factory.begin() as session:
        session.execute(
            update(TaskFailure).values(status=TaskFailureStatus.IGNORED, resolved_at=func.now())
        )
    assert state.alerts() == {}


def test_a_run_that_waits_or_is_at_work_is_no_problem(state: State) -> None:
    _stalled(state, DAY)
    state.set(WorkflowRun, execution_status=WorkflowExecutionStatus.WAITING_FOR_HUMAN)
    assert state.alerts() == {}
    assert state.look().waits["workflows that wait for a person"] == 1

    _stalled(state, DAY)
    with state.factory.begin() as session:
        session.execute(
            update(WorkflowLease)
            .where(WorkflowLease.id == state.world.ids[WorkflowRun])
            .values(owner="somebody", lease_until=datetime.now(UTC) + HOUR)
        )
    assert state.alerts() == {}


# --- Work that hangs ----------------------------------------------------------------------


def _waits(state: State, work: Work, age: timedelta) -> None:
    then = _ago(age)
    if work is Work.EMAILS:
        state.set(
            NotificationEmail, status=EmailStatus.PENDING, sent_at=None, reason=None,
            requested_at=then,
        )  # fmt: skip
    elif work is Work.INVITATIONS:
        state.set(UserInvitation, status=InvitationStatus.PENDING_SEND, updated_at=then)
    elif work is Work.IMPORTS:
        state.set(ImportJob, status=ImportStatus.VALIDATING, ended_at=None, updated_at=then)
    elif work is Work.DOCUMENTS:
        state.set(IngestionJob, status=JobStatus.PROCESSING, ended_at=None, updated_at=then)
    else:
        state.set(EvidenceItem, status=EvidenceStatus.CHECKING, created_at=then)


HANGS = {
    Work.EMAILS: (2 * HOUR, "notification_email", NotificationEmail),
    Work.INVITATIONS: (2 * HOUR, "user_invitation", UserInvitation),
    Work.IMPORTS: (30 * MINUTE, "import_job", ImportJob),
    Work.DOCUMENTS: (HOUR, "ingestion_job", IngestionJob),
    Work.FILE_CHECKS: (2 * HOUR, None, EvidenceItem),
}


@pytest.mark.parametrize("work", list(Work))
def test_work_that_hangs(state: State, work: Work) -> None:
    limit, kind, record = HANGS[work]
    _waits(state, work, limit - MINUTE)
    assert state.alerts() == {}
    _waits(state, work, limit + MINUTE)
    assert state.alerts() == {(C.WORK_HANGS, work): Level.WARNING}
    if kind is not None:
        # Its next try has a time.
        state.event(kind, record, planned_in=MINUTE)
        assert state.alerts() == {}


def test_an_email_that_waits_for_a_day_is_a_problem_in_any_case(state: State) -> None:
    _waits(state, Work.EMAILS, 25 * HOUR)
    state.event("notification_email", NotificationEmail, planned_in=MINUTE)

    assert state.alerts() == {(C.WORK_HANGS, "emails"): Level.WARNING}


def test_files_wait_as_they_should_when_the_scanner_is_off(state: State) -> None:
    _waits(state, Work.FILE_CHECKS, 9 * DAY)
    state.settings = state.settings.model_copy(update={"malware_scanner": MalwareScanner.OFF})

    assert state.alerts() == {}
    facts = state.look()
    assert facts.waits["files that wait, because the scanner is off"] == 1
    assert facts.switched_off == ("virus scanner", "backups", "deletion of old data")


def test_old_data_that_is_not_deleted_is_a_problem(state: State) -> None:
    with state.factory.begin() as session:
        session.add(RetentionSwitch(name="by_age", is_on=True, stopped="long_silence"))
        session.add(RetentionDay(kind="audit", day=date(2020, 1, 1), due=9, is_fine=False))
        session.add(RetentionDay(kind="chats", day=date(2020, 1, 2), due=9, is_fine=False))
        session.add(RetentionDay(kind="events", day=date(2020, 1, 2), due=9))
    facts = state.look()
    assert state.alerts() == {(C.DELETION_STOPPED, ""): Level.WARNING}
    assert "deletion of old data" not in facts.switched_off
    clock, more = facts.deletion_stopped
    # Only what the last day has found.
    assert "the clock may be wrong" in clock and more.endswith("(chats)")

    with state.factory.begin() as session:
        session.execute(update(RetentionDay).values(is_fine=True))
        session.execute(update(RetentionSwitch).values(stopped=None))
    assert state.alerts() == {}


def test_a_deletion_on_request_that_is_not_done_is_a_problem(state: State) -> None:
    ago = datetime.now(UTC) - timedelta(hours=2)
    for open_part in ("finished_at", "provider_done_at"):
        state.set(Erasure, requested_at=ago, finished_at=ago, provider_done_at=ago)
        assert state.alerts() == {}
        state.set(Erasure, **{open_part: None})
        assert state.alerts() == {(C.ERASURE_OPEN, ""): Level.WARNING}


def test_refused_emails_of_the_last_hour(state: State) -> None:
    state.set(NotificationEmail, status=EmailStatus.FAILED, reason="refused", sent_at=None)
    assert state.look().refused_emails == 1
    state.set(NotificationEmail, updated_at=_ago(2 * HOUR))
    assert state.look().refused_emails == 0
    # After a restore an admin decides about these. The provider has refused none of them.
    state.set(NotificationEmail, updated_at=_ago(MINUTE), reason=AFTER_RESTORE)
    assert state.look().refused_emails == 0


def test_an_import_that_failed_is_no_work_that_hangs(state: State) -> None:
    state.set(
        ImportJob, status=ImportStatus.FAILED, problem=ImportProblem.GAVE_UP, updated_at=_ago(DAY)
    )
    assert state.alerts() == {}


# --- Regular jobs -------------------------------------------------------------------------


def test_a_regular_job_that_failed_is_over_after_its_next_good_run(state: State) -> None:
    services = Services.build(state.settings, session_factory=state.factory)
    app = build_celery(state.settings, lambda: services)
    job = next(job for job in REGULAR_JOBS if job.run.__name__ == "expire_imports")
    task = app.tasks[job.name]

    for _ in range(3):
        task.on_failure(ServiceUnavailableError(), "some-id", (), {}, None)
    # One row, and not one for each run.
    with state.factory() as session:
        (row,) = session.scalars(select(TaskFailure)).all()
    assert (row.attempts, row.reference) == (3, {})
    assert state.alerts() == {(C.TASKS_FAILED, ""): Level.WARNING}

    assert task.apply().successful()
    assert state.alerts() == {}


def test_a_failed_task_of_an_event_stays_until_somebody_has_looked(state: State) -> None:
    record_task_failure(
        state.factory,
        task_name="general.commit_import",
        organization_id=None,
        reference={"task_id": "1"},
        error_class="ValueError",
    )
    assert state.alerts() == {(C.TASKS_FAILED, ""): Level.WARNING}
    assert state.look().failed_tasks == {"general.commit_import": 1}


def test_a_new_job_is_not_late_before_it_can_have_run(state: State) -> None:
    signs = Signs(state.factory)
    assert signs.expect(["job:new"])
    with state.factory.begin() as session:
        old = _ago(DAY)
        session.execute(
            update(BackgroundSign).where(BackgroundSign.name == "job:new").values(seen_at=old)
        )
    # What is known already is not touched.
    assert signs.expect(["job:new", "job:newer"])
    with state.factory() as session:
        seen = {row.name: row.seen_at for row in session.scalars(select(BackgroundSign))}
    assert seen["job:new"] == old
    assert seen["job:newer"] > _ago(MINUTE)


# --- The API, the disk and the certificate ------------------------------------------------


def _minutes(state: State) -> list[tuple[int, int, int]]:
    with state.factory() as session:
        return [
            (row.requests, row.failed, row.slow)
            for row in session.scalars(select(ApiMinute).order_by(ApiMinute.requests))
        ]


def test_the_api_is_missed_after_two_minutes(state: State) -> None:
    assert (C.API_SILENT, "") not in state.alerts()
    with state.factory.begin() as session:
        session.execute(update(ApiMinute).values(seen_at=_ago(3 * MINUTE)))
    assert state.alerts() == {(C.API_SILENT, ""): Level.CRITICAL}
    with state.factory.begin() as session:
        session.execute(delete(ApiMinute))
    assert state.alerts() == {(C.API_SILENT, ""): Level.CRITICAL}
    CountWriter(state.settings, RequestCounts()).write()
    assert state.alerts() == {}


def test_errors_and_slow_requests_come_and_go(state: State) -> None:
    counts = RequestCounts()
    writer = CountWriter(state.settings, counts)
    counts.put_back(Counted(requests=100, failed=30, slow=0))
    writer.write()
    assert state.alerts() == {(C.API_ERRORS, ""): Level.CRITICAL}
    # Another process of the API works well, and both together count.
    CountWriter(state.settings, other := RequestCounts()).write()
    other.put_back(Counted(requests=300))
    CountWriter(state.settings, other).write()
    assert state.alerts() == {(C.API_ERRORS, ""): Level.WARNING}
    # Nobody has to put anything back: it is over when it is over.
    with state.factory.begin() as session:
        session.execute(update(ApiMinute).values(minute=ApiMinute.minute - 6 * MINUTE))
    assert state.alerts() == {}

    counts.put_back(Counted(requests=100, slow=90))
    writer.write()
    assert state.alerts() == {(C.API_SLOW, ""): Level.WARNING}
    with state.factory.begin() as session:
        session.execute(update(ApiMinute).values(minute=ApiMinute.minute - 11 * MINUTE))
    assert state.alerts() == {}


def test_the_numbers_of_one_process_add_up_and_go_after_a_day(state: State) -> None:
    with state.factory.begin() as session:
        session.execute(delete(ApiMinute))
        session.add(ApiMinute(minute=_ago(25 * HOUR), process=uuid4(), requests=7))
        session.add(ApiMinute(minute=_ago(23 * HOUR), process=uuid4(), requests=8))
    counts = RequestCounts()
    writer = CountWriter(state.settings, counts)
    for seconds, failed in ((0.1, False), (3.0, False), (0.2, True)):
        counts.add(failed=failed, seconds=seconds)
    writer.write()
    counts.add(failed=False, seconds=1.5)
    writer.write()
    writer.write()
    found = _minutes(state)
    assert found[-1] == (8, 0, 0)
    assert (7, 0, 0) not in found
    # The minute can have ended between two of them.
    assert tuple(map(sum, zip(*found[:-1], strict=True))) == (4, 1, 2)


def test_without_the_database_no_number_gets_lost(state: State) -> None:
    counts = RequestCounts()
    counts.put_back(Counted(requests=5, failed=1, slow=2))
    away = state.settings.model_copy(
        update={"database_url": SecretStr("postgresql+psycopg://a:b@localhost:1/c")}
    )
    CountWriter(away, counts).write()
    assert counts.take() == Counted(requests=5, failed=1, slow=2)


def test_the_real_api_counts_its_requests(state: State) -> None:
    """Not the health checks: they come every few seconds, also while nothing works."""
    app = create_app(state.settings)
    with TestClient(app) as client:
        for path in ("/api/v1/me", "/api/v1/nothing", "/health/live", "/health/ready"):
            client.get(path)
    assert app.state.counts.take() == Counted(requests=2)


def test_the_disk_is_seen_once_and_before_the_folder_is_there(tmp_path: Path) -> None:
    found = disks({"files": tmp_path / "not" / "yet", "backups": tmp_path, "more": None})
    assert list(found) == ["files"]
    assert 0 < found["files"].free < found["files"].total


def test_the_certificate_is_read_also_when_it_is_over(tmp_path: Path, state: State) -> None:
    for days, seen in ((40, 39), (5, 4), (-1, -1)):
        certificates(tmp_path, "app.example.test", days=days)
        with _secured(tmp_path) as port:
            settings = state.settings.model_copy(
                update={
                    "proxy_address": f"127.0.0.1:{port}",
                    "frontend_url": "https://app.example.test",
                }
            )
            facts = look(settings, expected_work())
        # The first second of the last day is over already.
        assert facts.certificate_days in (seen, seen - 1)
    # The proxy is away now. That is no certificate that ends.
    gone = look(state.settings.model_copy(update={"proxy_address": "127.0.0.1:1"}), expected_work())
    assert gone.certificate_days is None
    assert "certificate" in gone.not_known


@contextmanager
def _secured(folder: Path) -> Iterator[int]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "fullchain.pem", folder / "privkey.pem")
    with socket.create_server(("127.0.0.1", 0)) as server:

        def answer() -> None:
            with suppress(OSError):
                while True:
                    plain, _ = server.accept()
                    with suppress(OSError), context.wrap_socket(plain, server_side=True) as one:
                        one.recv(1)

        Thread(target=answer, daemon=True).start()
        yield server.getsockname()[1]


# --- Signs of life ------------------------------------------------------------------------


def _signs(state: State) -> dict[str, int | None]:
    with state.factory() as session:
        return {row.name: row.value for row in session.scalars(select(BackgroundSign))}


def test_every_task_is_a_sign_of_life_of_its_queue(state: State) -> None:
    """Also one that fails. So a worker that is busy for long is not taken for a dead one."""
    services = Services.build(state.settings, session_factory=state.factory)
    app = build_celery(state.settings, lambda: services)
    with state.factory.begin() as session:
        session.execute(delete(BackgroundSign))

    app.tasks["notifications.send_email"].apply(args=[{"version": 0}])
    assert _signs(state) == {"queue:notifications": None}
    for queue in Queue:
        if queue is not Queue.INGESTION:
            app.tasks[sign_task(queue)].apply()
    assert set(_signs(state)) == {"queue:general", "queue:notifications", "queue:workflow"}


def test_a_sign_of_life_does_not_end_a_problem_of_the_regular_jobs(
    state: State, caplog: pytest.LogCaptureFixture
) -> None:
    """It needs no database. Otherwise there are two lines every minute while that is away."""
    caplog.set_level(logging.INFO, logger="app.workers.celery_app")
    services = Services.build(state.settings, session_factory=state.factory)
    app = build_celery(state.settings, lambda: services)
    job = app.tasks["general.expire_imports"]
    job.on_failure(ServiceUnavailableError(), "some-id", (), {}, None)
    for _ in range(3):
        app.tasks[sign_task(Queue.GENERAL)].apply()
    assert "work again" not in caplog.text
    # Nothing would ever close its failure, and nothing is lost with it.
    app.tasks[sign_task(Queue.GENERAL)].on_failure(ValueError(), "some-id", (), {}, None)
    assert state.look().failed_tasks == {"general.expire_imports": 1}
    job.apply()
    assert caplog.text.count("work again") == 1


def test_the_worker_for_documents_looks_after_the_scanner(state: State) -> None:
    with fake_clamav(Script(signature_days=8)) as scanner:
        services = replace(
            Services.build(state.settings, session_factory=state.factory), scanner=scanner
        )
        # A new process: it has given no sign yet.
        task = build_celery(state.settings, lambda: services).tasks[sign_task(Queue.INGESTION)]
        task.apply()
    assert _signs(state)[SCANNER] == 8
    assert state.alerts() == {(C.SIGNATURES_OLD, ""): Level.CRITICAL}

    # Now it is away, and that is no reason to fail.
    task = build_celery(state.settings, lambda: services).tasks[sign_task(Queue.INGESTION)]
    assert task.apply().successful()
    with state.factory.begin() as session:
        session.execute(
            update(BackgroundSign)
            .where(BackgroundSign.name == SCANNER)
            .values(seen_at=_ago(13 * MINUTE), value=0)
        )
    assert state.alerts() == {(C.SCANNER_AWAY, ""): Level.WARNING}


def test_beat_says_that_it_is_there_and_what_to_expect(
    state: State, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.workers.beat.get_settings", lambda: state.settings)
    with state.factory.begin() as session:
        session.execute(delete(BackgroundSign))
    app = build_celery(state.settings)
    scheduler = SigningScheduler(app=app, lazy=True)
    monkeypatch.setattr("celery.beat.Scheduler.tick", lambda *_: 60.0)

    assert app.conf.beat_scheduler == "app.workers.beat:SigningScheduler"
    assert scheduler.tick() == 60
    assert set(_signs(state)) == {BEAT, *(job_sign(job.name) for job in REGULAR_JOBS)}


# --- Somebody is away, or slow ------------------------------------------------------------


def test_a_slow_question_is_not_known_and_the_others_are(state: State) -> None:
    """Somebody holds a table. The state does not wait for it."""
    locked, done = threading.Event(), threading.Event()

    def hold() -> None:
        with state.factory.begin() as session:
            session.execute(text("LOCK TABLE import_jobs IN ACCESS EXCLUSIVE MODE"))
            locked.set()
            done.wait(20)

    thread = threading.Thread(target=hold)
    thread.start()
    assert locked.wait(5)
    try:
        started = time.monotonic()
        found = state.alerts()
        took = time.monotonic() - started
    finally:
        done.set()
        thread.join()

    assert found == {(C.NOT_KNOWN, "imports"): Level.WARNING}
    assert 1.5 < took < 6


def test_without_a_database_the_answer_is_quick_and_clear(
    state: State, capsys: pytest.CaptureFixture[str]
) -> None:
    away = state.settings.model_copy(
        update={"database_url": SecretStr("postgresql+psycopg://a:secret@127.0.0.1:1/x")}
    )
    started = time.monotonic()
    assert run(["state"], settings=away) == 4
    assert time.monotonic() - started < 5

    shown = capsys.readouterr()
    assert "database_away" in shown.out and "redis_away" in shown.out
    assert "secret" not in shown.out + shown.err


def test_the_command_and_the_health_check_say_the_same(
    state: State, capsys: pytest.CaptureFixture[str]
) -> None:
    redis_works = state.settings.model_copy(
        update={"redis_url": Settings(_env_file=None).redis_url}
    )

    def both(settings: Settings) -> tuple[int, str, int, str]:
        code = run(["state", "--json"], settings=settings)
        status = json.loads(capsys.readouterr().out)["status"]
        answer = TestClient(create_app(settings)).get("/health/background")
        assert set(answer.json()) == {"status"}
        return code, status, answer.status_code, answer.json()["status"]

    assert both(redis_works) == (0, "ok", 200, "ok")
    _waits(state, Work.IMPORTS, HOUR)
    assert both(redis_works) == (3, "warning", 200, "warning")
    assert both(state.settings) == (4, "critical", 503, "critical")


def test_the_state_names_no_person_and_no_organization(
    state: State, capsys: pytest.CaptureFixture[str]
) -> None:
    for work in Work:
        _waits(state, work, 9 * DAY)
    run(["state"], settings=state.settings)
    run(["state", "--json"], settings=state.settings)

    shown = capsys.readouterr().out
    assert str(state.world.organization_id) not in shown
    assert not [one for one in state.world.ids.values() if str(one) in shown]
    assert "@" not in shown


def test_big_tables_are_read_through_an_index(state: State) -> None:
    """Without it, PostgreSQL reads every run that has ever ended, every minute."""
    with state.factory() as session:
        session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(
            session.scalars(
                text(
                    "EXPLAIN SELECT count(*) FROM workflow_runs"
                    " WHERE execution_status IN ('pending', 'running') AND updated_at < now()"
                )
            )
        )
    assert "ix_workflow_runs_open" in plan
