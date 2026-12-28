"""Recovery of workflow runs (Phase 7, Part D): the executor's recover event, the reconciler, the
sweep, the deletion of old checkpoints, and the operator's commands.

The database is shared by the whole test run, and these jobs work across organizations. So each
test dates its own run far back, which puts it first, and looks only at its own rows.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.workflow_runs.ports import RECOVER_EVENT
from app.application.workflow_runs.runs import STAND_IN_VERSION
from app.commands.__main__ import run as run_command
from app.common.types import (
    ActionSource,
    ActorType,
    AuditOutcome,
    OutboxStatus,
    TaskFailureStatus,
)
from app.config import Settings
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.checkpointing.factory import Checkpoints
from app.infrastructure.database.models import (
    AuditEvent,
    EventReceipt,
    OutboxEvent,
    TaskFailure,
    WorkflowLease,
    WorkflowRun,
)
from app.infrastructure.execution.failures import add_task_failure
from app.infrastructure.execution.leases import HeldLease
from app.infrastructure.execution.operations import (
    RefusedError,
    dismiss_failure,
    overview,
    recover_run,
    retry_event,
    stalled_runs,
)
from app.infrastructure.execution.recovery import (
    STALLED,
    SWEEP_TASK,
    delete_old_checkpoints,
    reconcile_workflows,
    sweep_stalled_workflows,
)
from app.infrastructure.execution.retries import is_transient
from app.infrastructure.execution.store import SqlWorkflowStore
from app.workflows.executor import EventKind, Outcome, WorkflowEvent, WorkflowExecutor
from tests.integration.little_graph import VERSION, LittleGraph, Script
from tests.integration.world import World, build_world, typed_reason

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
LONG_AGO = datetime(2001, 1, 1, tzinfo=UTC)
STALL = 300
LIMIT = 3


@dataclass
class Line:
    factory: Factory
    script: Script
    executor: WorkflowExecutor
    checkpoints: Checkpoints
    settings: Settings

    def new_run(self, **values: Any) -> tuple[World, UUID]:
        world = build_world(self.factory)
        run_id = world.ids[WorkflowRun]
        self.change(
            run_id,
            **{
                "graph_version": VERSION,
                "execution_status": WorkflowExecutionStatus.RUNNING,
                **values,
            },
        )
        return world, run_id

    def change(self, run_id: UUID, **values: Any) -> None:
        with self.factory.begin() as session:
            session.execute(update(WorkflowRun).where(WorkflowRun.id == run_id).values(**values))

    def stall(self, run_id: UUID, **values: Any) -> None:
        """Unchanged since long ago. ``updated_at`` given here is not set by ``onupdate``."""
        self.change(run_id, updated_at=LONG_AGO, **values)

    def event(self, world: World, run_id: UUID, kind: EventKind, key: str | None = None) -> Any:
        return self.executor.handle(
            WorkflowEvent(
                event_id=uuid4(),
                organization_id=world.organization_id,
                run_id=run_id,
                kind=kind,
                wake_key=key,
            )
        )

    def row(self, run_id: UUID) -> WorkflowRun:
        with self.factory() as session:
            return session.get_one(WorkflowRun, run_id)

    def recover_events(self, run_id: UUID) -> list[OutboxEvent]:
        with self.factory() as session:
            return list(
                session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.event_type == RECOVER_EVENT,
                        OutboxEvent.aggregate_id == run_id,
                    )
                ).all()
            )

    def failures(self, **reference: str) -> list[TaskFailure]:
        with self.factory() as session:
            query = select(TaskFailure)
            for name, value in reference.items():
                query = query.where(TaskFailure.reference[name].astext == value)
            return list(session.scalars(query).all())

    def audits(self, resource_id: UUID) -> list[AuditEvent]:
        """Of commands and the sweep only: the test graph audits its own steps too."""
        with self.factory() as session:
            return list(
                session.scalars(
                    select(AuditEvent)
                    .where(
                        AuditEvent.resource_id == resource_id,
                        or_(
                            AuditEvent.source == ActionSource.COMMAND,
                            AuditEvent.action == "workflow_run.failed",
                        ),
                    )
                    .order_by(AuditEvent.created_at)
                ).all()
            )

    def has_checkpoint(self, run_id: UUID) -> bool:
        config: Any = {"configurable": {"thread_id": str(run_id)}}
        return self.checkpoints.saver().get_tuple(config) is not None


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
    yield Line(session_factory, script, executor, checkpoints, db_settings)
    checkpoints.close()


def _reconcile(line: Line) -> int:
    return reconcile_workflows(line.factory, stall_seconds=STALL, recover_limit=LIMIT)


def _sweep(line: Line) -> int:
    return sweep_stalled_workflows(line.factory, stall_seconds=600, recover_limit=LIMIT)


# --- The recover event --------------------------------------------------------------------


def test_a_recover_event_starts_a_run_that_never_began(line: Line) -> None:
    world, run_id = line.new_run(execution_status=WorkflowExecutionStatus.PENDING)

    assert line.event(world, run_id, EventKind.RECOVER) is Outcome.RECOVERED

    assert line.script.ran(run_id) == ["prepare", "wait"]
    assert line.row(run_id).execution_status is WorkflowExecutionStatus.WAITING_FOR_HUMAN
    # The start event that comes late finds the run waiting.
    assert line.event(world, run_id, EventKind.START) is Outcome.IGNORED_STALE


def test_a_recover_event_lets_a_waiting_node_look_again(line: Line) -> None:
    """That a node of the lifecycle waits again when nothing is decided is in the proof (s08)."""
    world, run_id = line.new_run()
    line.event(world, run_id, EventKind.START)

    # The decision is there, but its event was lost.
    line.script.decided.add(str(run_id))
    assert line.event(world, run_id, EventKind.RECOVER) is Outcome.RECOVERED
    assert line.row(run_id).execution_status is WorkflowExecutionStatus.COMPLETED
    assert line.script.ran(run_id) == ["prepare", "wait", "wait", "finish"]


def test_a_recover_event_saves_where_an_ended_graph_stands(line: Line) -> None:
    world, run_id = line.new_run()
    line.script.decided.add(str(run_id))
    line.event(world, run_id, EventKind.START)
    # As if the worker had died after the last checkpoint, before it saved the progress.
    line.change(run_id, execution_status=WorkflowExecutionStatus.RUNNING, finished_at=None)

    assert line.event(world, run_id, EventKind.RECOVER) is Outcome.RECOVERED

    run = line.row(run_id)
    assert run.execution_status is WorkflowExecutionStatus.COMPLETED
    assert run.finished_at is not None
    assert line.script.ran(run_id) == ["prepare", "wait", "finish"]


def test_a_stale_event_brings_a_row_that_is_behind_up_to_date(line: Line) -> None:
    """A try moved the graph on and failed before it saved that; its retry is stale (proof s12)."""
    world, run_id = line.new_run()
    line.event(world, run_id, EventKind.START)
    line.change(run_id, execution_status=WorkflowExecutionStatus.RUNNING, waiting_for=None)

    assert line.event(world, run_id, EventKind.WAKE, "review:other") is Outcome.IGNORED_STALE

    run = line.row(run_id)
    assert run.execution_status is WorkflowExecutionStatus.WAITING_FOR_HUMAN
    assert run.waiting_for == f"review:{run_id}"
    assert line.script.ran(run_id) == ["prepare", "wait"]


def test_progress_resets_the_tries_and_a_failure_has_an_end(line: Line) -> None:
    world, run_id = line.new_run(recover_count=2)
    line.event(world, run_id, EventKind.START)
    assert line.row(run_id).recover_count == 0

    other, failing = line.new_run()
    line.script.decided.add(str(failing))
    line.script.fail_once[str(failing)] = "permanent"
    with pytest.raises(ValueError, match="a bug"):
        line.event(other, failing, EventKind.START)
    assert line.row(failing).finished_at is not None


# --- The reconciler and the sweep ---------------------------------------------------------


def test_the_reconciler_sends_a_stalled_run_on(line: Line) -> None:
    world, run_id = line.new_run()
    line.stall(run_id)

    assert _reconcile(line) >= 1

    [event] = line.recover_events(run_id)
    assert event.organization_id == world.organization_id
    assert event.payload == {
        "complaint_id": str(line.row(run_id).complaint_id),
        "run_id": str(run_id),
        "run_number": 1,
    }
    run = line.row(run_id)
    assert run.recover_count == 1
    # It is not quiet any more, so the next minute sends nothing.
    _reconcile(line)
    assert len(line.recover_events(run_id)) == 1

    # The executor does the rest.
    assert line.event(world, run_id, EventKind.RECOVER) is Outcome.RECOVERED
    assert line.row(run_id).recover_count == 0


def test_the_reconciler_leaves_runs_that_are_fine(line: Line) -> None:
    _, waiting = line.new_run(execution_status=WorkflowExecutionStatus.WAITING_FOR_HUMAN)
    _, stand_in = line.new_run(graph_version=STAND_IN_VERSION)
    _, at_limit = line.new_run(recover_count=LIMIT)
    world, held = line.new_run()
    for run_id in (waiting, stand_in, at_limit, held):
        line.stall(run_id)

    with HeldLease(line.factory, world.organization_id, held, seconds=30):
        _reconcile(line)

    for run_id in (waiting, stand_in, at_limit, held):
        assert line.recover_events(run_id) == []


def test_the_sweep_fails_a_run_the_reconciler_gave_up_on(line: Line) -> None:
    world, run_id = line.new_run(recover_count=LIMIT)
    _, still_trying = line.new_run(recover_count=LIMIT - 1)
    line.stall(run_id)
    line.stall(still_trying)

    assert _sweep(line) >= 1

    run = line.row(run_id)
    assert run.execution_status is WorkflowExecutionStatus.FAILED
    assert run.last_error_code == STALLED
    assert run.finished_at is not None
    [failure] = line.failures(run_id=str(run_id))
    assert failure.task_name == SWEEP_TASK
    assert failure.organization_id == world.organization_id
    assert failure.reference == {"run_id": str(run_id), "complaint_id": str(run.complaint_id)}
    [audit] = line.audits(run_id)
    assert (audit.action, audit.outcome) == ("workflow_run.failed", AuditOutcome.FAILED)
    assert (audit.actor_type, audit.source) == (ActorType.SYSTEM, ActionSource.WORKER)
    assert audit.organization_id == world.organization_id
    assert (audit.reason, audit.changes) == (
        STALLED,
        {
            "from_status": "running",
            "complaint_id": str(run.complaint_id),
            "recover_count": run.recover_count,
        },
    )
    assert line.row(still_trying).execution_status is WorkflowExecutionStatus.RUNNING


def test_old_checkpoints_of_ended_runs_are_deleted(line: Line) -> None:
    world, done = line.new_run()
    line.script.decided.add(str(done))
    line.event(world, done, EventKind.START)
    other, failed = line.new_run()
    line.script.decided.add(str(failed))
    line.script.fail_once[str(failed)] = "permanent"
    with pytest.raises(ValueError, match="a bug"):
        line.event(other, failed, EventKind.START)
    third, recent = line.new_run()
    line.script.decided.add(str(recent))
    line.event(third, recent, EventKind.START)
    line.change(done, finished_at=LONG_AGO)
    line.change(failed, finished_at=LONG_AGO)

    deleted = delete_old_checkpoints(line.factory, line.checkpoints.saver, retention_days=30)

    assert deleted >= 1
    assert not line.has_checkpoint(done)
    assert line.row(done).checkpoints_deleted_at is not None
    # The business records stay.
    assert line.row(done).execution_status is WorkflowExecutionStatus.COMPLETED
    # A failed run keeps them for ``workflows recover``; a recent one too.
    assert line.has_checkpoint(failed)
    assert line.has_checkpoint(recent)
    assert line.row(recent).checkpoints_deleted_at is None


# --- The operator's commands --------------------------------------------------------------


def test_a_failed_run_is_recovered_with_a_reason(line: Line) -> None:
    world, run_id = line.new_run(recover_count=LIMIT)
    line.event(world, run_id, EventKind.START)
    line.script.decided.add(str(run_id))
    line.stall(run_id, execution_status=WorkflowExecutionStatus.RUNNING, recover_count=LIMIT)
    _sweep(line)
    assert line.row(run_id).execution_status is WorkflowExecutionStatus.FAILED

    recovered = recover_run(line.factory, run_id, "  database was down;   fixed  ")

    assert recovered.from_status == "failed"
    assert recovered.failures_resolved == 1
    run = line.row(run_id)
    assert run.execution_status is WorkflowExecutionStatus.RUNNING
    assert run.last_error_code is None
    assert run.finished_at is None
    assert run.recover_count == 0
    [event] = line.recover_events(run_id)
    assert event.id == recovered.event_id
    [failure] = line.failures(run_id=str(run_id))
    assert failure.status is TaskFailureStatus.RESOLVED
    [_failed, audit] = line.audits(run_id)
    assert audit.action == "workflow_run.recovered"
    assert audit.source is ActionSource.COMMAND
    assert typed_reason(line.factory, audit) == "database was down; fixed"
    assert audit.organization_id == world.organization_id

    assert line.event(world, run_id, EventKind.RECOVER) is Outcome.RECOVERED
    assert line.row(run_id).execution_status is WorkflowExecutionStatus.COMPLETED


def test_what_cannot_be_recovered(line: Line) -> None:
    _, done = line.new_run(execution_status=WorkflowExecutionStatus.COMPLETED)
    _, stand_in = line.new_run(graph_version=STAND_IN_VERSION)
    _, deleted = line.new_run(
        execution_status=WorkflowExecutionStatus.FAILED, checkpoints_deleted_at=LONG_AGO
    )
    world, held = line.new_run()

    for run_id, refusal in (
        (done, "has ended"),
        (stand_in, "stand-in"),
        (deleted, "were deleted"),
        (uuid4(), "no workflow run"),
    ):
        with pytest.raises(RefusedError, match=refusal):
            recover_run(line.factory, run_id, "try")
    with (
        HeldLease(line.factory, world.organization_id, held, seconds=30),
        pytest.raises(RefusedError, match="holds this run"),
    ):
        recover_run(line.factory, held, "try")
    with pytest.raises(RefusedError, match="reason"):
        recover_run(line.factory, held, "   ")
    assert line.recover_events(held) == []
    assert line.audits(held) == []


def _failed_event(line: Line, world: World) -> UUID:
    event_id = uuid4()
    with line.factory.begin() as session:
        session.add(
            OutboxEvent(
                id=event_id,
                organization_id=world.organization_id,
                event_type="ComplaintApproved",
                aggregate_type="complaint",
                aggregate_id=uuid4(),
                payload={},
                status=OutboxStatus.FAILED,
                attempt_count=10,
                last_error="ServiceUnavailableError",
            )
        )
        add_task_failure(
            session,
            task_name="outbox.dispatch",
            organization_id=world.organization_id,
            reference={"event_id": str(event_id), "event_type": "ComplaintApproved"},
            error_class="ServiceUnavailableError",
        )
    return event_id


def test_an_event_is_retried_with_a_reason(line: Line) -> None:
    world = build_world(line.factory)
    event_id = _failed_event(line, world)

    retried = retry_event(line.factory, event_id, "Redis is back")

    assert (retried.from_status, retried.failures_resolved) == ("failed", 1)
    with line.factory() as session:
        event = session.get_one(OutboxEvent, event_id)
        assert event.status is OutboxStatus.PENDING
        assert event.attempt_count == 0
        assert event.last_error is None
    [audit] = line.audits(event_id)
    assert audit.action == "outbox_event.retried"
    assert typed_reason(line.factory, audit) == "Redis is back"

    with pytest.raises(RefusedError, match="still waiting"):
        retry_event(line.factory, event_id, "again")
    with line.factory.begin() as session:
        session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .values(status=OutboxStatus.DISPATCHED, dispatched_at=func.now())
        )
        session.add(
            EventReceipt(
                organization_id=world.organization_id, event_id=event_id, consumer="workflow"
            )
        )
    with pytest.raises(RefusedError, match="already handled"):
        retry_event(line.factory, event_id, "again")
    with pytest.raises(RefusedError, match="no event"):
        retry_event(line.factory, uuid4(), "again")


def test_a_failure_is_dismissed_with_a_reason(line: Line) -> None:
    world = build_world(line.factory)
    event_id = _failed_event(line, world)
    [failure] = line.failures(event_id=str(event_id))

    assert dismiss_failure(line.factory, failure.id, "a test event") == world.organization_id

    [after] = line.failures(event_id=str(event_id))
    assert after.status is TaskFailureStatus.IGNORED
    assert after.resolved_at is not None
    [audit] = line.audits(failure.id)
    assert audit.action == "task_failure.dismissed"
    with pytest.raises(RefusedError, match="already ignored"):
        dismiss_failure(line.factory, failure.id, "again")


def test_the_operator_sees_stalled_runs(line: Line) -> None:
    _, run_id = line.new_run()
    line.stall(run_id)

    assert run_id in [run.id for run in stalled_runs(line.factory, stall_seconds=STALL)]
    seen = overview(line.factory, stall_seconds=STALL, retention_days=30)
    assert seen.stalled >= 1
    assert seen.by_status["running"] >= 1


def test_the_commands_print_and_refuse(
    line: Line, capsys: pytest.CaptureFixture[str], db_settings: Settings
) -> None:
    _, run_id = line.new_run(execution_status=WorkflowExecutionStatus.FAILED)
    line.stall(run_id, execution_status=WorkflowExecutionStatus.FAILED)

    assert run_command(["workflows", "status"], settings=db_settings) == 0
    assert "Workflow runs by status:" in capsys.readouterr().out
    assert run_command(["workflows", "stalled"], settings=db_settings) == 0
    assert str(run_id) in capsys.readouterr().out

    assert (
        run_command(
            ["workflows", "recover", str(run_id), "--reason", "checked"], settings=db_settings
        )
        == 0
    )
    assert "will be sent on" in capsys.readouterr().out
    assert line.row(run_id).execution_status is WorkflowExecutionStatus.RUNNING

    unknown = ["workflows", "retry-event", str(uuid4()), "--reason", "x"]
    assert run_command(unknown, settings=db_settings) == 1
    assert "Nothing was changed." in capsys.readouterr().err
    with pytest.raises(SystemExit):
        # The reason is required.
        run_command(["workflows", "recover", str(run_id)], settings=db_settings)


def test_a_lease_that_ran_out_is_not_live(line: Line) -> None:
    world, run_id = line.new_run()
    line.stall(run_id)
    with line.factory.begin() as session:
        session.execute(
            update(WorkflowLease)
            .where(WorkflowLease.id == run_id)
            .values(owner="dead-worker", lease_until=LONG_AGO, fencing_token=5)
        )

    _reconcile(line)

    assert len(line.recover_events(run_id)) == 1
    assert world.organization_id == line.recover_events(run_id)[0].organization_id
