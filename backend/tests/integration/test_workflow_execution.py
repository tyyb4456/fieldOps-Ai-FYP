"""The running of workflows (Phase 7, Part A): checkpoints, leases, the executor, failures.

The graph here is a small test graph with the real shape: a step with an effect, a wait for a
person that looks in the database first, and a last step with an effect. The lifecycle graph
comes in Part B and uses the same executor.
"""

import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.workflow_runs.actor import workflow_actor
from app.application.workflow_runs.ports import Fence
from app.application.workflow_runs.runs import EndWorkflowRun, StartWorkflowRun
from app.common.exceptions import (
    ServiceUnavailableError,
    WorkflowBusyError,
    WorkflowLeaseLostError,
)
from app.common.types import OutboxStatus, TaskFailureStatus
from app.config import Settings
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.checkpointing.factory import (
    CHECKPOINT_SCHEMA,
    Checkpoints,
    setup_checkpointer,
)
from app.infrastructure.database.models import (
    AuditEvent,
    Complaint,
    EventReceipt,
    OutboxEvent,
    TaskFailure,
    WorkflowLease,
    WorkflowRun,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork, unit_of_work_factory
from app.infrastructure.execution.failures import add_task_failure, record_task_failure
from app.infrastructure.execution.leases import (
    HeldLease,
    lease_holder,
    release_lease,
    renew_lease,
    take_lease,
)
from app.infrastructure.execution.retries import is_transient
from app.infrastructure.execution.store import SqlWorkflowStore
from app.infrastructure.outbox.dispatcher import DISPATCH_TASK, MAX_ATTEMPTS, OutboxDispatcher
from app.workflows.executor import (
    EventKind,
    Outcome,
    UnknownGraphVersionError,
    WorkflowEvent,
    WorkflowExecutor,
    WorkflowRunNotFoundError,
)
from app.workflows.ports import RECEIPT_CONSUMER
from tests.integration.little_graph import VERSION, LittleGraph, Script
from tests.integration.world import World, build_world

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


# --- Fixtures -----------------------------------------------------------------------------


@dataclass
class Line:
    factory: Factory
    script: Script
    executor: WorkflowExecutor
    settings: Settings

    def new_run(self, *, version: str = VERSION) -> tuple[World, UUID]:
        """The world's first run of its complaint, started with this graph."""
        world = build_world(self.factory)
        run_id = world.ids[WorkflowRun]
        with self.factory.begin() as session:
            session.execute(
                update(WorkflowRun)
                .where(WorkflowRun.id == run_id)
                .values(graph_version=version, execution_status=WorkflowExecutionStatus.RUNNING)
            )
        return world, run_id

    def event(
        self, world: World, run_id: UUID, kind: EventKind, wake_key: str | None = None
    ) -> WorkflowEvent:
        return WorkflowEvent(
            event_id=uuid4(),
            organization_id=world.organization_id,
            run_id=run_id,
            kind=kind,
            wake_key=wake_key,
        )

    def run_row(self, run_id: UUID) -> WorkflowRun:
        with self.factory() as session:
            return session.get_one(WorkflowRun, run_id)

    def effects(self, run_id: UUID, action: str) -> int:
        with self.factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(AuditEvent)
                    .where(AuditEvent.resource_id == run_id, AuditEvent.action == action)
                )
                or 0
            )


@pytest.fixture
def line(session_factory: Factory, db_settings: Settings) -> Iterator[Line]:
    script = Script()
    checkpoints = Checkpoints(db_settings)
    executor = WorkflowExecutor(
        SqlWorkflowStore(session_factory, lease_seconds=6),
        checkpoints.saver,
        {VERSION: LittleGraph(session_factory, script)},
        is_transient=is_transient,
        step_limit=20,
    )
    yield Line(session_factory, script, executor, db_settings)
    checkpoints.close()


# --- The executor -------------------------------------------------------------------------


def test_a_run_waits_for_a_person_without_holding_anything(line: Line) -> None:
    world, run_id = line.new_run()

    started = line.executor.handle(line.event(world, run_id, EventKind.START))

    assert started is Outcome.STARTED
    run = line.run_row(run_id)
    assert run.execution_status is WorkflowExecutionStatus.WAITING_FOR_HUMAN
    assert run.waiting_for == f"review:{run_id}"
    assert run.current_stage == "review"
    # The task has ended and released the lease: nothing waits in a worker.
    assert lease_holder(line.factory, run_id)[0] is None
    assert line.script.ran(run_id) == ["prepare", "wait"]


def test_the_same_event_twice_has_one_effect(line: Line) -> None:
    world, run_id = line.new_run()
    start = line.event(world, run_id, EventKind.START)

    assert line.executor.handle(start) is Outcome.STARTED
    assert line.executor.handle(start) is Outcome.DUPLICATE
    # A second start event finds a run that has begun.
    assert line.executor.handle(line.event(world, run_id, EventKind.START)) is (
        Outcome.IGNORED_STALE
    )
    assert line.effects(run_id, "test.prepared") == 1


def test_only_the_waiting_key_wakes_the_run(line: Line) -> None:
    world, run_id = line.new_run()
    line.executor.handle(line.event(world, run_id, EventKind.START))

    wrong = line.event(world, run_id, EventKind.WAKE, "review:somebody-else")
    assert line.executor.handle(wrong) is Outcome.IGNORED_STALE

    line.script.decided.add(str(run_id))
    right = line.event(world, run_id, EventKind.WAKE, f"review:{run_id}")
    assert line.executor.handle(right) is Outcome.RESUMED

    run = line.run_row(run_id)
    assert run.execution_status is WorkflowExecutionStatus.COMPLETED
    assert run.finished_at is not None and run.waiting_for is None
    # The waiting step ran again on waking (Doc 06 §6.2); the step before it did not.
    assert line.script.ran(run_id) == ["prepare", "wait", "wait", "finish"]
    assert line.effects(run_id, "test.prepared") == 1
    assert line.effects(run_id, "test.finished") == 1
    # Later events find a finished run.
    late = line.event(world, run_id, EventKind.WAKE, f"review:{run_id}")
    assert line.executor.handle(late) is Outcome.IGNORED_FINISHED


def test_a_decision_before_the_wait_is_found(line: Line) -> None:
    """Spike A, scenario 14: the person decided before the run got to its wait."""
    world, run_id = line.new_run()
    line.script.decided.add(str(run_id))

    assert line.executor.handle(line.event(world, run_id, EventKind.START)) is Outcome.STARTED

    assert line.run_row(run_id).execution_status is WorkflowExecutionStatus.COMPLETED
    assert line.script.ran(run_id) == ["prepare", "wait", "finish"]


def test_a_run_that_died_on_the_way_continues_from_its_checkpoint(line: Line) -> None:
    world, run_id = line.new_run()
    line.executor.handle(line.event(world, run_id, EventKind.START))
    line.script.decided.add(str(run_id))
    line.script.fail_once[str(run_id)] = "passing"

    wake = line.event(world, run_id, EventKind.WAKE, f"review:{run_id}")
    with pytest.raises(ServiceUnavailableError):
        line.executor.handle(wake)
    # No receipt, so the task is tried again, and the run is not marked as failed.
    assert line.run_row(run_id).execution_status is WorkflowExecutionStatus.RUNNING

    assert line.executor.handle(wake) is Outcome.RECOVERED
    assert line.run_row(run_id).execution_status is WorkflowExecutionStatus.COMPLETED
    # The step that failed ran again; nothing before it did.
    assert line.script.ran(run_id) == ["prepare", "wait", "wait", "finish", "finish"]
    assert line.effects(run_id, "test.prepared") == 1


def test_a_recover_event_continues_a_run(line: Line) -> None:
    world, run_id = line.new_run()
    line.script.decided.add(str(run_id))
    line.script.fail_once[str(run_id)] = "passing"
    with pytest.raises(ServiceUnavailableError):
        line.executor.handle(line.event(world, run_id, EventKind.START))

    assert line.executor.handle(line.event(world, run_id, EventKind.RECOVER)) is (Outcome.RECOVERED)
    assert line.run_row(run_id).execution_status is WorkflowExecutionStatus.COMPLETED


def test_a_permanent_error_fails_the_run(line: Line) -> None:
    world, run_id = line.new_run()
    line.script.decided.add(str(run_id))
    line.script.fail_once[str(run_id)] = "permanent"

    with pytest.raises(ValueError, match="a bug"):
        line.executor.handle(line.event(world, run_id, EventKind.START))

    run = line.run_row(run_id)
    assert run.execution_status is WorkflowExecutionStatus.FAILED
    assert run.last_error_code == "ValueError"
    assert line.executor.handle(line.event(world, run_id, EventKind.RECOVER)) is (
        Outcome.IGNORED_FINISHED
    )


def test_events_of_runs_that_cannot_go_on(line: Line) -> None:
    world, run_id = line.new_run()
    wake = line.event(world, run_id, EventKind.WAKE, f"review:{run_id}")
    assert line.executor.handle(wake) is Outcome.IGNORED_NOT_STARTED

    with line.factory.begin() as session:
        session.execute(
            update(WorkflowRun)
            .where(WorkflowRun.id == run_id)
            .values(execution_status=WorkflowExecutionStatus.CANCELLED)
        )
    assert line.executor.handle(line.event(world, run_id, EventKind.START)) is (
        Outcome.IGNORED_CANCELLED
    )
    assert line.script.ran(run_id) == []

    with pytest.raises(WorkflowRunNotFoundError):
        line.executor.handle(line.event(world, uuid4(), EventKind.START))
    other, old_run = line.new_run(version="gone-0")
    with pytest.raises(UnknownGraphVersionError):
        line.executor.handle(line.event(other, old_run, EventKind.START))


def test_two_workers_never_advance_one_run_at_once(line: Line) -> None:
    """Spike A, scenario 4: the second one is busy and tries again later."""
    world, run_id = line.new_run()
    key = str(run_id)
    line.script.hold[key] = threading.Event()
    line.script.entered[key] = threading.Event()
    results: list[object] = []

    def first() -> None:
        results.append(line.executor.handle(line.event(world, run_id, EventKind.START)))

    worker = threading.Thread(target=first)
    worker.start()
    assert line.script.entered[key].wait(30)

    with pytest.raises(WorkflowBusyError):
        line.executor.handle(line.event(world, run_id, EventKind.RECOVER))
    line.script.hold[key].set()
    worker.join(30)

    assert results == [Outcome.STARTED]
    assert line.script.ran(run_id) == ["prepare", "wait"]


def test_the_receipt_names_the_workflow(line: Line) -> None:
    world, run_id = line.new_run()
    start = line.event(world, run_id, EventKind.START)
    line.executor.handle(start)
    with line.factory() as session:
        consumers = session.scalars(
            select(EventReceipt.consumer).where(EventReceipt.event_id == start.event_id)
        ).all()
    assert consumers == [RECEIPT_CONSUMER]


# --- Leases and fencing -------------------------------------------------------------------


def test_a_lease_is_taken_over_only_after_it_ran_out(line: Line) -> None:
    world, run_id = line.new_run()
    organization = world.organization_id

    # The world's lease is released, with token 1.
    first = take_lease(line.factory, organization, run_id, owner="one", seconds=1)
    assert first.token == 2
    with pytest.raises(WorkflowBusyError):
        take_lease(line.factory, organization, run_id, owner="two", seconds=1)

    time.sleep(1.3)
    second = take_lease(line.factory, organization, run_id, owner="two", seconds=30)
    assert second.token == 3
    # The first holder notices when it renews, and its release changes nothing.
    assert not renew_lease(line.factory, first, owner="one", seconds=30)
    release_lease(line.factory, first, owner="one")
    assert lease_holder(line.factory, run_id) == ("two", 3)

    release_lease(line.factory, second, owner="two")
    assert take_lease(line.factory, organization, run_id, owner="three", seconds=1).token == 4


def test_a_worker_that_lost_the_lease_cannot_write(line: Line) -> None:
    world, run_id = line.new_run(version="stand-in")
    actor = workflow_actor(world.organization_id)
    open_unit_of_work = unit_of_work_factory(line.factory)
    old = take_lease(line.factory, world.organization_id, run_id, owner="old", seconds=1)
    time.sleep(1.3)
    new = take_lease(line.factory, world.organization_id, run_id, owner="new", seconds=30)

    with pytest.raises(WorkflowLeaseLostError):
        EndWorkflowRun(open_unit_of_work).execute(
            actor, world.ids[Complaint], 1, WorkflowExecutionStatus.COMPLETED, fence=old
        )
    assert line.run_row(run_id).execution_status is WorkflowExecutionStatus.RUNNING
    with pytest.raises(WorkflowLeaseLostError):
        EndWorkflowRun(open_unit_of_work).execute(
            actor,
            world.ids[Complaint],
            1,
            WorkflowExecutionStatus.COMPLETED,
            fence=Fence(run_id=uuid4(), token=1),
        )

    EndWorkflowRun(open_unit_of_work).execute(
        actor, world.ids[Complaint], 1, WorkflowExecutionStatus.COMPLETED, fence=new
    )
    assert line.run_row(run_id).execution_status is WorkflowExecutionStatus.COMPLETED
    # Without a fence (the stand-in), the use case works as before.
    other = build_world(line.factory)
    assert StartWorkflowRun(open_unit_of_work).execute(
        workflow_actor(other.organization_id), other.ids[Complaint], 1
    )


def test_a_takeover_waits_for_a_write_that_checked_the_lease(line: Line) -> None:
    """The check holds the lease row until its transaction ends, so the new holder cannot
    start before that write is committed."""
    world, run_id = line.new_run()
    fence = take_lease(line.factory, world.organization_id, run_id, owner="old", seconds=1)
    time.sleep(1.3)
    taken: list[Fence] = []

    with SqlUnitOfWork(line.factory, workflow_actor(world.organization_id)) as uow:
        uow.leases.check(fence)
        thief = threading.Thread(
            target=lambda: taken.append(
                take_lease(line.factory, world.organization_id, run_id, owner="new", seconds=30)
            )
        )
        thief.start()
        thief.join(0.7)
        assert taken == []
        uow.commit()
    thief.join(10)
    assert [new.token for new in taken] == [fence.token + 1]


def test_a_held_lease_is_renewed_and_notices_a_takeover(line: Line) -> None:
    world, run_id = line.new_run()
    with HeldLease(line.factory, world.organization_id, run_id, seconds=3) as held:
        time.sleep(4)
        assert not held.lost
        assert lease_holder(line.factory, run_id) == (held.owner, held.fence.token)

        # Somebody takes it over, as if the renewals had stopped.
        with line.factory.begin() as session:
            session.execute(
                update(WorkflowLease)
                .where(WorkflowLease.id == run_id)
                .values(lease_until=func.now() - text("interval '1 second'"))
            )
        take_lease(line.factory, world.organization_id, run_id, owner="thief", seconds=30)
        time.sleep(1.5)
        assert held.lost
    assert lease_holder(line.factory, run_id)[0] == "thief"


# --- The checkpointer ---------------------------------------------------------------------


def test_the_checkpoint_tables_are_in_their_own_schema(
    db_settings: Settings, session_factory: Factory
) -> None:
    setup_checkpointer(db_settings)  # a second time changes nothing
    with session_factory() as session:
        tables = set(
            session.scalars(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"),
                {"s": CHECKPOINT_SCHEMA},
            )
        )
        public = set(
            session.scalars(
                text(
                    "SELECT table_name FROM information_schema.tables"
                    " WHERE table_schema = 'public' AND table_name LIKE 'checkpoint%'"
                )
            )
        )
    assert {"checkpoints", "checkpoint_blobs", "checkpoint_writes"} <= tables
    assert public == set()


def test_the_checkpointer_recovers_after_its_connections_broke(
    line: Line, session_factory: Factory
) -> None:
    world, run_id = line.new_run()
    line.executor.handle(line.event(world, run_id, EventKind.START))
    database = line.settings.database_url.get_secret_value().rsplit("/", 1)[-1]

    with session_factory.begin() as session:
        killed = session.scalar(
            text(
                "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
                " WHERE application_name = 'fieldops-checkpoints' AND datname = :d"
            ),
            {"d": database},
        )
    assert killed and killed > 0

    line.script.decided.add(str(run_id))
    wake = line.event(world, run_id, EventKind.WAKE, f"review:{run_id}")
    assert line.executor.handle(wake) is Outcome.RESUMED
    assert line.run_row(run_id).execution_status is WorkflowExecutionStatus.COMPLETED


# --- Failed tasks -------------------------------------------------------------------------


def test_a_failure_is_saved_once_and_counted(session_factory: Factory, org_a: World) -> None:
    reference = {"event_id": str(uuid4()), "event_type": "Test"}
    for _ in range(2):
        record_task_failure(
            session_factory,
            task_name="test.task",
            organization_id=org_a.organization_id,
            reference=reference,
            error_class="ValueError",
        )
    with session_factory() as session:
        rows = session.scalars(
            select(TaskFailure).where(
                TaskFailure.reference["event_id"].astext == reference["event_id"]
            )
        ).all()
    assert [(row.attempts, row.status) for row in rows] == [(2, TaskFailureStatus.OPEN)]

    with session_factory.begin() as session, pytest.raises(ValueError, match="IDs only"):
        add_task_failure(
            session,
            task_name="test.task",
            organization_id=None,
            reference={"message": "the customer wrote this"},
            error_class="ValueError",
        )


def test_an_event_that_gives_up_is_saved_as_a_failure(
    session_factory: Factory, org_a: World
) -> None:
    with session_factory.begin() as session:
        event = OutboxEvent(
            organization_id=org_a.organization_id,
            event_type="TestBroken",
            aggregate_type="test",
            aggregate_id=uuid4(),
            payload={},
            attempt_count=MAX_ATTEMPTS - 1,
        )
        session.add(event)
        session.flush()
        event_id = event.id

    def broken(_: object) -> None:
        raise ValueError("no")

    counts = OutboxDispatcher(
        session_factory, {"TestBroken": broken}, org_a.organization_id
    ).run_once()

    assert counts.failed == 1
    with session_factory() as session:
        assert session.get_one(OutboxEvent, event_id).status is OutboxStatus.FAILED
        failure = session.scalars(
            select(TaskFailure).where(TaskFailure.reference["event_id"].astext == str(event_id))
        ).one()
    assert failure.task_name == DISPATCH_TASK
    assert failure.error_class == "ValueError"
    assert failure.organization_id == org_a.organization_id
