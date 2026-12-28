"""A workflow event through the outbox, a real Redis, and a worker on the ``workflow`` queue."""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest
import redis
from celery import Celery
from celery.contrib.testing.worker import start_worker
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.imports.events import CHECK_EVENT
from app.common.types import OutboxStatus, TaskFailureStatus
from app.config import Settings
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import OutboxEvent, TaskFailure, WorkflowRun
from app.infrastructure.outbox.dispatcher import DispatchCounts, OutboxDispatcher
from app.workers.celery_app import build_celery
from app.workers.jobs import Queue, Services
from app.workers.publisher import celery_handlers
from app.workers.workflow import (
    WORKFLOW_TASK,
    WorkflowEnvelope,
    WorkflowRouter,
    WorkflowRuntime,
)
from app.workflows.executor import EventKind, WorkflowEvent
from tests.integration.little_graph import VERSION, LittleGraph, Script
from tests.integration.signin import FakeClerk
from tests.integration.world import World, build_world

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
EVENT = "TestWorkflowEvent"


@dataclass(frozen=True)
class FakeRouter:
    """The payload names the run and what the event does."""

    event_types: frozenset[str] = frozenset({EVENT})

    def route(self, envelope: WorkflowEnvelope) -> WorkflowEvent | None:
        if envelope.ids.get("run_id") is None:
            return None
        return WorkflowEvent(
            event_id=envelope.event_id,
            organization_id=envelope.organization_id,
            run_id=UUID(str(envelope.ids["run_id"])),
            kind=EventKind(str(envelope.ids["kind"])),
            wake_key=None
            if envelope.ids.get("wake_key") is None
            else str(envelope.ids["wake_key"]),
            correlation_id=envelope.correlation_id,
        )


@dataclass
class Line:
    app: Celery
    factory: Factory
    script: Script
    world: World

    @property
    def run_id(self) -> UUID:
        return self.world.ids[WorkflowRun]

    def event(self, **payload: Any) -> UUID:
        with self.factory.begin() as session:
            row = OutboxEvent(
                organization_id=self.world.organization_id,
                event_type=EVENT,
                aggregate_type="workflow_run",
                aggregate_id=self.run_id,
                payload=payload,
            )
            session.add(row)
            session.flush()
            return row.id

    def dispatch(self) -> DispatchCounts:
        handlers = celery_handlers(self.app, workflow_events={EVENT})
        return OutboxDispatcher(self.factory, handlers, self.world.organization_id).run_once()

    def run(self) -> WorkflowRun:
        with self.factory() as session:
            return session.get_one(WorkflowRun, self.run_id)


def _wait_for(check: Callable[[], bool]) -> None:
    end = time.monotonic() + 30
    while not check():
        assert time.monotonic() < end, "the worker did not do it in time"
        time.sleep(0.1)


@pytest.fixture
def line(session_factory: Factory, db_settings: Settings) -> Iterator[Line]:
    url = Settings(_env_file=None).redis_url
    script = Script()
    world = build_world(session_factory)
    with session_factory.begin() as session:
        run = session.get_one(WorkflowRun, world.ids[WorkflowRun])
        run.graph_version = VERSION
        run.execution_status = WorkflowExecutionStatus.RUNNING
    services = Services.build(db_settings, session_factory=session_factory, provider=FakeClerk())

    def router(_: Factory) -> WorkflowRouter:
        return FakeRouter()

    runtime = WorkflowRuntime.build(
        db_settings,
        session_factory,
        definitions={VERSION: LittleGraph(session_factory, script)},
        router=router,
    )
    app = build_celery(
        db_settings.model_copy(update={"redis_url": url}), lambda: services, lambda: runtime
    )
    prefix = f"test-{uuid4().hex}:"
    app.conf.broker_transport_options = {
        **app.conf.broker_transport_options,
        "global_keyprefix": prefix,
    }
    yield Line(app, session_factory, script, world)
    app.close()
    runtime.checkpoints.close()
    with redis.Redis.from_url(url.get_secret_value()) as client:
        for name in client.scan_iter(f"{prefix}*"):
            client.delete(name)


def _worker(line: Line) -> Any:
    return start_worker(
        line.app,
        pool="solo",
        perform_ping_check=False,
        shutdown_timeout=30,
        queues=[Queue.WORKFLOW.value],
    )


def test_a_workflow_runs_and_waits_in_the_workflow_queue(line: Line) -> None:
    started = line.event(run_id=str(line.run_id), kind="start")
    assert line.dispatch().dispatched == 1

    with _worker(line):
        _wait_for(lambda: line.run().execution_status is WorkflowExecutionStatus.WAITING_FOR_HUMAN)
        line.script.decided.add(str(line.run_id))
        line.event(run_id=str(line.run_id), kind="wake", wake_key=f"review:{line.run_id}")
        assert line.dispatch().dispatched == 1
        _wait_for(lambda: line.run().execution_status is WorkflowExecutionStatus.COMPLETED)

    with line.factory() as session:
        assert session.get_one(OutboxEvent, started).status is OutboxStatus.DISPATCHED
    assert line.script.ran(line.run_id) == ["prepare", "wait", "wait", "finish"]


def test_a_permanent_failure_is_saved_and_not_tried_again(line: Line) -> None:
    unknown = uuid4()
    event_id = line.event(run_id=str(unknown), kind="start")
    line.dispatch()

    def saved() -> list[TaskFailure]:
        with line.factory() as session:
            return list(
                session.scalars(
                    select(TaskFailure).where(
                        TaskFailure.reference["event_id"].astext == str(event_id)
                    )
                )
            )

    with _worker(line):
        _wait_for(lambda: bool(saved()))
    [failure] = saved()
    assert failure.task_name == WORKFLOW_TASK
    assert failure.error_class == "WORKFLOW_RUN_NOT_FOUND"
    assert (failure.attempts, failure.status) == (1, TaskFailureStatus.OPEN)
    assert failure.organization_id == line.world.organization_id


def test_an_event_cannot_have_two_consumers(line: Line) -> None:
    with pytest.raises(ValueError, match="one consumer"):
        celery_handlers(line.app, workflow_events={CHECK_EVENT})


def test_other_queues_do_not_take_workflow_events(line: Line) -> None:
    assert line.app.conf.task_routes[WORKFLOW_TASK] == {"queue": Queue.WORKFLOW.value}
    # Without ``-Q`` a worker does not listen to it.
    assert Queue.WORKFLOW.value not in line.app.conf.task_queues
