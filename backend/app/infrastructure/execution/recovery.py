"""Runs that stalled, events that got lost, and checkpoints that are no longer needed (Doc 08 §15,
ADR 0011, ADR 0016).

- The **reconciler** (every minute) finds runs that are ``pending`` or ``running``, have no
  live lease, and did not change for ``WORKFLOW_STALL_SECONDS``: a worker died, or the message
  was lost. It writes a ``WorkflowRecover`` event for each and counts the try in
  ``recover_count``. The executor reads the checkpoint and does what fits (``EventKind.RECOVER``),
  so recovery never depends on the broker alone, and the reconciler needs no checkpoint.
- The **sweep** (every 10 minutes) marks a run as ``failed`` (``STALLED``) when the reconciler
  has tried ``WORKFLOW_RECOVER_LIMIT`` times and the last try is longer ago than a task may run.
  It is then in ``task_failures``, and a person decides (``workflows recover``).
- The **deletion** (every hour) deletes the checkpoints of runs that were completed or cancelled
  ``CHECKPOINT_RETENTION_DAYS`` ago. Failed runs keep theirs for ``workflows recover``.
- The **lost events** (every 10 minutes) were sent to a worker, and no worker has ever said that it
  is done with them. Redis can lose its messages. Then a complaint would stay as it is for ever,
  because its run waits for a person who has decided already. They are sent again.

All of them work across organizations, without a person, and repeating them does no harm.
"""

import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from sqlalchemy import ColumnElement, String, and_, cast, exists, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.workflow_runs.ports import RECOVER_EVENT
from app.application.workflow_runs.runs import STAND_IN_VERSION
from app.common.types import ActionSource, ActorType, AuditOutcome, OutboxStatus
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import (
    EventReceipt,
    OutboxEvent,
    TaskFailure,
    WorkflowLease,
    WorkflowRun,
)
from app.infrastructure.execution.failures import add_task_failure
from app.infrastructure.outbox.writer import SqlOutbox
from app.infrastructure.repositories.reliability import SqlAuditLog

logger = logging.getLogger(__name__)

# Written into ``last_error_code`` and ``task_failures`` by the sweep.
STALLED = "STALLED"
SWEEP_TASK = "general.sweep_stalled_workflows"
FOUND_AT_ONCE = 100
# Longer than a message can be with a worker that died (15 minutes), and than all tries of a task.
LOST_AFTER = timedelta(minutes=30)
# Older ones have waited for a person for so long that a person has to look.
LOOKS_BACK = timedelta(days=7)
LOST_AT_ONCE = 1000

# Statuses in which a run should move by itself. A run that waits for a person is not stalled.
MOVING = (WorkflowExecutionStatus.PENDING, WorkflowExecutionStatus.RUNNING)
# Its checkpoints may go after the retention time.
CLOSED = (WorkflowExecutionStatus.COMPLETED, WorkflowExecutionStatus.CANCELLED)


class Checkpointer(Protocol):
    """What the deletion needs of LangGraph's saver (only the checkpointer factory imports it)."""

    def delete_thread(self, thread_id: str) -> None: ...


def system_actor(organization_id: UUID, source: ActionSource) -> ActorContext:
    """Without any permission: these jobs call no use case."""
    return ActorContext(actor_type=ActorType.SYSTEM, organization_id=organization_id, source=source)


def lease_is_live() -> ColumnElement[bool]:
    """Somebody holds the run's lease now, so it is not stalled, however long it takes."""
    return exists().where(
        WorkflowLease.id == WorkflowRun.id,
        WorkflowLease.owner.is_not(None),
        WorkflowLease.lease_until >= func.now(),
    )


def _quiet_for(seconds: int) -> ColumnElement[bool]:
    return WorkflowRun.updated_at < func.now() - func.make_interval(0, 0, 0, 0, 0, 0, seconds)


def is_stalled(seconds: int) -> ColumnElement[bool]:
    """A run of a graph that should move by itself, but nobody has moved it for ``seconds``."""
    return (
        WorkflowRun.execution_status.in_(MOVING)
        & WorkflowRun.graph_version.is_not(None)
        & (WorkflowRun.graph_version != STAND_IN_VERSION)
        & _quiet_for(seconds)
        & ~lease_is_live()
    )


def add_recover_event(session: Session, run: WorkflowRun, source: ActionSource) -> UUID:
    """In the caller's transaction. Goes to the ``workflow`` queue like any lifecycle event."""
    return SqlOutbox(session, system_actor(run.organization_id, source)).add(
        event_type=RECOVER_EVENT,
        aggregate_type="workflow_run",
        aggregate_id=run.id,
        payload={
            "complaint_id": str(run.complaint_id),
            "run_id": str(run.id),
            "run_number": run.run_number,
        },
    )


def reconcile_workflows(
    session_factory: sessionmaker[Session], *, stall_seconds: int, recover_limit: int
) -> int:
    """How many runs were sent on."""
    with session_factory.begin() as session:
        runs = session.scalars(
            select(WorkflowRun)
            .where(is_stalled(stall_seconds), WorkflowRun.recover_count < recover_limit)
            .order_by(WorkflowRun.updated_at)
            .limit(FOUND_AT_ONCE)
            # Two reconcilers at once pass each other by.
            .with_for_update(skip_locked=True)
        ).all()
        for run in runs:
            add_recover_event(session, run, ActionSource.WORKER)
            # Also moves ``updated_at``, so the next try comes after another quiet time.
            run.recover_count += 1
            logger.warning(
                "stalled workflow run sent on",
                extra={
                    "workflow_id": str(run.id),
                    "complaint_id": str(run.complaint_id),
                    "status": run.execution_status,
                    "recover_count": run.recover_count,
                },
            )
    return len(runs)


def sweep_stalled_workflows(
    session_factory: sessionmaker[Session], *, stall_seconds: int, recover_limit: int
) -> int:
    """How many runs were marked as failed. ``stall_seconds`` is the hard time limit of a task:
    the reconciler's last try has certainly ended by then."""
    with session_factory.begin() as session:
        runs = session.scalars(
            select(WorkflowRun)
            .where(is_stalled(stall_seconds), WorkflowRun.recover_count >= recover_limit)
            .order_by(WorkflowRun.updated_at)
            .limit(FOUND_AT_ONCE)
            .with_for_update(skip_locked=True)
        ).all()
        for run in runs:
            from_status = str(run.execution_status)
            run.execution_status = WorkflowExecutionStatus.FAILED
            run.last_error_code = STALLED
            run.waiting_for = None
            run.finished_at = datetime.now(UTC)
            add_task_failure(
                session,
                task_name=SWEEP_TASK,
                organization_id=run.organization_id,
                reference={"run_id": str(run.id), "complaint_id": str(run.complaint_id)},
                error_class=STALLED,
            )
            SqlAuditLog(session, system_actor(run.organization_id, ActionSource.WORKER)).record(
                action="workflow_run.failed",
                resource_type="workflow_run",
                resource_id=run.id,
                outcome=AuditOutcome.FAILED,
                reason=STALLED,
                changes={
                    "from_status": from_status,
                    "complaint_id": str(run.complaint_id),
                    "recover_count": run.recover_count,
                },
            )
            logger.error(
                "stalled workflow run failed",
                extra={"workflow_id": str(run.id), "complaint_id": str(run.complaint_id)},
            )
    return len(runs)


def was_never_handled() -> ColumnElement[bool]:
    """A handled event has a receipt, and one whose task gave up is among the failures: there a
    person decides."""
    return and_(
        ~exists().where(EventReceipt.event_id == OutboxEvent.id),
        ~exists().where(TaskFailure.reference["event_id"].astext == cast(OutboxEvent.id, String)),
    )


def send_lost_events(
    session: Session, event_types: Collection[str], *, sent_before: datetime, since: datetime
) -> int:
    """In the caller's transaction. How many are sent again. An event that is only slow comes twice
    then, which changes nothing (Doc 08 §10)."""
    event = OutboxEvent
    lost = session.scalars(
        select(event.id)
        .where(
            event.status == OutboxStatus.DISPATCHED,
            event.dispatched_at < sent_before,
            event.dispatched_at >= since,
            event.event_type.in_(event_types),
            was_never_handled(),
        )
        .order_by(event.dispatched_at)
        .limit(LOST_AT_ONCE)
        .with_for_update(skip_locked=True)
    ).all()
    now = func.now()
    session.execute(
        update(event)
        .where(event.id.in_(lost))
        .values(
            status=OutboxStatus.PENDING,
            dispatched_at=None,
            attempt_count=0,
            available_at=now,
            due_at=now,
            last_error=None,
        )
    )
    return len(lost)


def resend_lost_events(
    session_factory: sessionmaker[Session],
    event_types: Collection[str],
    *,
    now: datetime | None = None,
) -> int:
    now = now or datetime.now(UTC)
    with session_factory.begin() as session:
        count = send_lost_events(
            session, event_types, sent_before=now - LOST_AFTER, since=now - LOOKS_BACK
        )
    if count:
        logger.warning("events that nobody has handled are sent again", extra={"n": count})
    return count


def _closed_long_ago(days: int) -> ColumnElement[bool]:
    return (
        WorkflowRun.execution_status.in_(CLOSED)
        & WorkflowRun.checkpoints_deleted_at.is_(None)
        & (WorkflowRun.finished_at < func.now() - func.make_interval(0, 0, 0, days))
    )


def delete_old_checkpoints(
    session_factory: sessionmaker[Session],
    saver: Callable[[], Checkpointer],
    *,
    retention_days: int,
) -> int:
    """Of how many runs. A run is marked only after its checkpoints are gone, so a crash in
    between means only that they are deleted again, which changes nothing."""
    total = 0
    while True:
        with session_factory() as session:
            run_ids: Sequence[UUID] = session.scalars(
                select(WorkflowRun.id)
                .where(_closed_long_ago(retention_days))
                .order_by(WorkflowRun.finished_at)
                .limit(FOUND_AT_ONCE)
            ).all()
        if not run_ids:
            return total
        checkpoints = saver()
        for run_id in run_ids:
            checkpoints.delete_thread(str(run_id))
        with session_factory.begin() as session:
            session.execute(
                update(WorkflowRun)
                .where(WorkflowRun.id.in_(run_ids))
                .values(checkpoints_deleted_at=func.now())
            )
        total += len(run_ids)
        if len(run_ids) < FOUND_AT_ONCE:
            return total


@dataclass(frozen=True, slots=True)
class Housekeeping:
    """The three jobs with their settings, for the worker."""

    session_factory: sessionmaker[Session]
    saver: Callable[[], Checkpointer]
    stall_seconds: int
    recover_limit: int
    hard_limit_seconds: int
    retention_days: int

    def reconcile(self) -> int:
        return reconcile_workflows(
            self.session_factory,
            stall_seconds=self.stall_seconds,
            recover_limit=self.recover_limit,
        )

    def sweep(self) -> int:
        return sweep_stalled_workflows(
            self.session_factory,
            # Never sooner than the reconciler would act.
            stall_seconds=max(self.hard_limit_seconds, self.stall_seconds),
            recover_limit=self.recover_limit,
        )

    def delete_checkpoints(self) -> int:
        return delete_old_checkpoints(
            self.session_factory, self.saver, retention_days=self.retention_days
        )
