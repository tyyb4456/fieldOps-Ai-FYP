"""What an operator can see and do about runs and failed tasks (Doc 06 §15, Doc 08 §17).

Only commands use these (``python -m app.commands workflows ...``): they need access to the
server, not a login (ADR 0011, recommendation 15). Everything that changes something writes an
audit event with the operator's reason, in the same transaction. Nothing here edits a
checkpoint: a run is sent on with a ``WorkflowRecover`` event, and the executor decides from its
checkpoint what to do.

They show IDs, statuses, and codes only, never text of a person.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, String, cast, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.workflow_runs.runs import STAND_IN_VERSION
from app.common.types import ActionSource, OutboxStatus, TaskFailureStatus
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import (
    EventReceipt,
    OutboxEvent,
    TaskFailure,
    WorkflowRun,
)
from app.infrastructure.execution.recovery import (
    CLOSED,
    add_recover_event,
    is_stalled,
    lease_is_live,
    system_actor,
)
from app.infrastructure.repositories.reliability import SqlAuditLog

REASON_MAX = 500
LISTED_AT_ONCE = 50

_WAITING = (
    WorkflowExecutionStatus.WAITING_FOR_HUMAN,
    WorkflowExecutionStatus.WAITING_FOR_EXTERNAL_INPUT,
)


class RefusedError(Exception):
    """The operation was not done; the message says why, for the operator."""


def checked_reason(reason: str) -> str:
    cleaned = " ".join(reason.split())
    if not cleaned:
        raise RefusedError("A reason is needed.")
    if len(cleaned) > REASON_MAX:
        raise RefusedError(f"The reason may have at most {REASON_MAX} characters.")
    return cleaned


# --- Seeing ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Overview:
    by_status: dict[str, int]
    # The oldest run in each waiting status: when it last changed.
    oldest_wait: dict[str, datetime]
    stalled: int
    open_failures: int
    checkpoints_due: int


@dataclass(frozen=True, slots=True)
class RunLine:
    id: UUID
    organization_id: UUID
    complaint_id: UUID
    run_number: int
    status: str
    stage: str | None
    waiting_for: str | None
    recover_count: int
    error_code: str | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class FailureLine:
    id: UUID
    organization_id: UUID | None
    task_name: str
    reference: dict[str, str]
    error_class: str
    attempts: int
    last_failed_at: datetime


def overview(
    session_factory: sessionmaker[Session], *, stall_seconds: int, retention_days: int
) -> Overview:
    with session_factory() as session:
        by_status = {
            str(status): count
            for status, count in session.execute(
                select(WorkflowRun.execution_status, func.count()).group_by(
                    WorkflowRun.execution_status
                )
            ).all()
        }
        oldest_wait = {
            str(status): oldest
            for status, oldest in session.execute(
                select(WorkflowRun.execution_status, func.min(WorkflowRun.updated_at))
                .where(WorkflowRun.execution_status.in_(_WAITING))
                .group_by(WorkflowRun.execution_status)
            ).all()
        }
        stalled = session.scalar(
            select(func.count()).select_from(WorkflowRun).where(is_stalled(stall_seconds))
        )
        open_failures = session.scalar(
            select(func.count())
            .select_from(TaskFailure)
            .where(TaskFailure.status == TaskFailureStatus.OPEN)
        )
        checkpoints_due = session.scalar(
            select(func.count())
            .select_from(WorkflowRun)
            .where(
                WorkflowRun.execution_status.in_(CLOSED),
                WorkflowRun.checkpoints_deleted_at.is_(None),
                WorkflowRun.finished_at < func.now() - func.make_interval(0, 0, 0, retention_days),
            )
        )
    return Overview(
        by_status=by_status,
        oldest_wait=oldest_wait,
        stalled=stalled or 0,
        open_failures=open_failures or 0,
        checkpoints_due=checkpoints_due or 0,
    )


def _line(run: WorkflowRun) -> RunLine:
    return RunLine(
        id=run.id,
        organization_id=run.organization_id,
        complaint_id=run.complaint_id,
        run_number=run.run_number,
        status=str(run.execution_status),
        stage=run.current_stage,
        waiting_for=run.waiting_for,
        recover_count=run.recover_count,
        error_code=run.last_error_code,
        updated_at=run.updated_at,
    )


def stalled_runs(session_factory: sessionmaker[Session], *, stall_seconds: int) -> list[RunLine]:
    """Stalled runs and failed runs, the oldest first."""
    with session_factory() as session:
        runs = session.scalars(
            select(WorkflowRun)
            .where(
                or_(
                    is_stalled(stall_seconds),
                    WorkflowRun.execution_status == WorkflowExecutionStatus.FAILED,
                )
            )
            .order_by(WorkflowRun.updated_at)
            .limit(LISTED_AT_ONCE)
        ).all()
        return [_line(run) for run in runs]


def open_failures(session_factory: sessionmaker[Session]) -> list[FailureLine]:
    with session_factory() as session:
        rows = session.scalars(
            select(TaskFailure)
            .where(TaskFailure.status == TaskFailureStatus.OPEN)
            .order_by(TaskFailure.last_failed_at.desc())
            .limit(LISTED_AT_ONCE)
        ).all()
        return [
            FailureLine(
                id=row.id,
                organization_id=row.organization_id,
                task_name=row.task_name,
                reference={name: str(value) for name, value in row.reference.items()},
                error_class=row.error_class,
                attempts=row.attempts,
                last_failed_at=row.last_failed_at,
            )
            for row in rows
        ]


# --- Doing -------------------------------------------------------------------------------


def _resolve(session: Session, *conditions: ColumnElement[bool]) -> int:
    resolved = session.execute(
        update(TaskFailure)
        .where(TaskFailure.status == TaskFailureStatus.OPEN, or_(*conditions))
        .values(status=TaskFailureStatus.RESOLVED, resolved_at=func.now())
        .returning(TaskFailure.id)
    ).all()
    return len(resolved)


def _reference(name: str) -> ColumnElement[str]:
    value: ColumnElement[str] = TaskFailure.reference[name].astext
    return value


@dataclass(frozen=True, slots=True)
class Recovered:
    event_id: UUID
    from_status: str
    failures_resolved: int


def recover_run(session_factory: sessionmaker[Session], run_id: UUID, reason: str) -> Recovered:
    """Sends a run on: a stalled or failed one, or one that waits while its event was lost (its
    waiting node looks in the database again). Raises ``RefusedError``."""
    reason = checked_reason(reason)
    with session_factory.begin() as session:
        run = session.scalars(
            select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update()
        ).one_or_none()
        if run is None:
            raise RefusedError("There is no workflow run with this ID.")
        if run.graph_version is None or run.graph_version == STAND_IN_VERSION:
            raise RefusedError("Runs of the stand-in have no checkpoint and cannot be recovered.")
        if run.execution_status in CLOSED:
            raise RefusedError(f"The run has ended ({run.execution_status}).")
        if run.checkpoints_deleted_at is not None:
            raise RefusedError("The checkpoints of this run were deleted.")
        if session.scalar(select(lease_is_live()).where(WorkflowRun.id == run.id)):
            raise RefusedError("A worker holds this run now. Try again when it has let go.")
        from_status = str(run.execution_status)
        if run.execution_status is WorkflowExecutionStatus.FAILED:
            run.execution_status = WorkflowExecutionStatus.RUNNING
            run.last_error_code = None
            run.finished_at = None
        run.recover_count = 0
        event_id = add_recover_event(session, run, ActionSource.COMMAND)
        # The run will read the database again, so the failed events of its complaint are
        # no longer needed.
        events_of_complaint = select(cast(OutboxEvent.id, String)).where(
            OutboxEvent.organization_id == run.organization_id,
            OutboxEvent.payload["complaint_id"].astext == str(run.complaint_id),
        )
        resolved = _resolve(
            session,
            _reference("run_id") == str(run.id),
            _reference("event_id").in_(events_of_complaint),
        )
        SqlAuditLog(session, system_actor(run.organization_id, ActionSource.COMMAND)).record(
            action="workflow_run.recovered",
            resource_type="workflow_run",
            resource_id=run.id,
            reason=reason,
            changes={
                "from_status": from_status,
                "event_id": str(event_id),
                "failures_resolved": resolved,
            },
        )
    return Recovered(event_id=event_id, from_status=from_status, failures_resolved=resolved)


@dataclass(frozen=True, slots=True)
class Retried:
    event_type: str
    from_status: str
    failures_resolved: int


def retry_event(session_factory: sessionmaker[Session], event_id: UUID, reason: str) -> Retried:
    """The dispatcher sends the event again: one it gave up on, or one whose task gave up.
    Raises ``RefusedError``."""
    reason = checked_reason(reason)
    with session_factory.begin() as session:
        event = session.scalars(
            select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update()
        ).one_or_none()
        if event is None:
            raise RefusedError("There is no event with this ID.")
        if event.status is OutboxStatus.PENDING:
            raise RefusedError("The event is still waiting for the dispatcher.")
        if session.scalar(select(EventReceipt.id).where(EventReceipt.event_id == event.id)):
            raise RefusedError("The event was already handled.")
        from_status = str(event.status)
        event.status = OutboxStatus.PENDING
        event.attempt_count = 0
        event.available_at = event.due_at = datetime.now(UTC)
        event.dispatched_at = None
        event.last_error = None
        event.claimed_by = None
        event.claimed_until = None
        resolved = _resolve(session, _reference("event_id") == str(event.id))
        SqlAuditLog(session, system_actor(event.organization_id, ActionSource.COMMAND)).record(
            action="outbox_event.retried",
            resource_type="outbox_event",
            resource_id=event.id,
            reason=reason,
            changes={
                "event_type": event.event_type,
                "from_status": from_status,
                "failures_resolved": resolved,
            },
        )
        return Retried(
            event_type=event.event_type, from_status=from_status, failures_resolved=resolved
        )


def dismiss_failure(
    session_factory: sessionmaker[Session], failure_id: UUID, reason: str
) -> UUID | None:
    """Nobody will try it again. Returns its organization; a failure of no organization has no
    audit event (``audit_events`` belongs to organizations), only the log of the command."""
    reason = checked_reason(reason)
    with session_factory.begin() as session:
        failure = session.scalars(
            select(TaskFailure).where(TaskFailure.id == failure_id).with_for_update()
        ).one_or_none()
        if failure is None:
            raise RefusedError("There is no task failure with this ID.")
        if failure.status is not TaskFailureStatus.OPEN:
            raise RefusedError(f"The failure is already {failure.status}.")
        failure.status = TaskFailureStatus.IGNORED
        failure.resolved_at = datetime.now(UTC)
        if failure.organization_id is not None:
            SqlAuditLog(
                session, system_actor(failure.organization_id, ActionSource.COMMAND)
            ).record(
                action="task_failure.dismissed",
                resource_type="task_failure",
                resource_id=failure.id,
                reason=reason,
                changes={"task_name": failure.task_name, "error_class": failure.error_class},
            )
        return failure.organization_id
