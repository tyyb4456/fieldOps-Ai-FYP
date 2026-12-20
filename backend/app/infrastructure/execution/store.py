"""Implements ``app.workflows.ports.WorkflowStore`` with SQLAlchemy.

Every write that belongs to a holder of the lease checks the fencing token in its own
transaction, as the use cases do.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.application.workflow_runs.ports import Fence
from app.common.exceptions import WorkflowLeaseLostError
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import EventReceipt, WorkflowLease, WorkflowRun
from app.infrastructure.execution.leases import HeldLease
from app.workflows.ports import RECEIPT_CONSUMER, Held, RunInfo, RunProgress

_ENDED = (
    WorkflowExecutionStatus.COMPLETED,
    WorkflowExecutionStatus.FAILED,
    WorkflowExecutionStatus.CANCELLED,
)


def _check(session: Session, fence: Fence) -> None:
    held = session.execute(
        select(WorkflowLease.fencing_token, WorkflowLease.owner)
        .where(WorkflowLease.id == fence.run_id)
        .with_for_update(read=True)
    ).one_or_none()
    if held is None or held.owner is None or held.fencing_token != fence.token:
        raise WorkflowLeaseLostError()


def _receipt(session: Session, organization_id: UUID, event_id: UUID) -> None:
    session.execute(
        insert(EventReceipt)
        .values(organization_id=organization_id, event_id=event_id, consumer=RECEIPT_CONSUMER)
        .on_conflict_do_nothing(index_elements=[EventReceipt.event_id, EventReceipt.consumer])
    )


def _open_run(held: Held) -> ColumnElement[bool]:
    return and_(WorkflowRun.id == held.fence.run_id, WorkflowRun.execution_status.not_in(_ENDED))


class SqlWorkflowStore:
    def __init__(self, session_factory: sessionmaker[Session], *, lease_seconds: int) -> None:
        self._session_factory = session_factory
        self._lease_seconds = lease_seconds

    def run(self, organization_id: UUID, run_id: UUID) -> RunInfo | None:
        with self._session_factory() as session:
            row = session.scalars(
                select(WorkflowRun).where(
                    WorkflowRun.organization_id == organization_id, WorkflowRun.id == run_id
                )
            ).one_or_none()
            if row is None:
                return None
            return RunInfo(
                id=row.id,
                organization_id=row.organization_id,
                complaint_id=row.complaint_id,
                run_number=row.run_number,
                graph_version=row.graph_version,
                execution_status=row.execution_status,
            )

    def handled(self, organization_id: UUID, event_id: UUID) -> bool:
        with self._session_factory() as session:
            found = session.scalar(
                select(EventReceipt.id).where(
                    EventReceipt.organization_id == organization_id,
                    EventReceipt.event_id == event_id,
                    EventReceipt.consumer == RECEIPT_CONSUMER,
                )
            )
        return found is not None

    @contextmanager
    def hold(self, organization_id: UUID, run_id: UUID) -> Iterator[Held]:
        with HeldLease(
            self._session_factory, organization_id, run_id, seconds=self._lease_seconds
        ) as held:
            yield held

    def begin(self, held: Held) -> None:
        with self._session_factory.begin() as session:
            _check(session, held.fence)
            session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == held.fence.run_id, WorkflowRun.execution_status.not_in(_ENDED)
                )
                .values(execution_status=WorkflowExecutionStatus.RUNNING)
            )

    def record(
        self, held: Held, organization_id: UUID, event_id: UUID, progress: RunProgress
    ) -> None:
        with self._session_factory.begin() as session:
            _check(session, held.fence)
            _receipt(session, organization_id, event_id)
            session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == held.fence.run_id, WorkflowRun.execution_status.not_in(_ENDED)
                )
                .values(
                    execution_status=progress.status,
                    current_stage=progress.stage,
                    waiting_for=progress.waiting_for,
                    last_error_code=None,
                    # It moved, so the reconciler may try again from scratch.
                    recover_count=0,
                    finished_at=datetime.now(UTC) if progress.status in _ENDED else None,
                )
            )

    def ignore(self, organization_id: UUID, event_id: UUID) -> None:
        with self._session_factory.begin() as session:
            _receipt(session, organization_id, event_id)

    def fail(self, held: Held, error_code: str) -> None:
        with self._session_factory.begin() as session:
            _check(session, held.fence)
            session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == held.fence.run_id, WorkflowRun.execution_status.not_in(_ENDED)
                )
                .values(
                    execution_status=WorkflowExecutionStatus.FAILED,
                    last_error_code=error_code,
                    waiting_for=None,
                    finished_at=datetime.now(UTC),
                )
            )
