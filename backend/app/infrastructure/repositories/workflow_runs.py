"""Workflow runs of complaints, and the check of their leases."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.workflow_runs.ports import Fence, WorkflowRunRecord
from app.common.exceptions import WorkflowLeaseLostError
from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind
from app.infrastructure.database.models import WorkflowLease, WorkflowRun
from app.infrastructure.repositories.base import TenantRepository


def _record(row: WorkflowRun) -> WorkflowRunRecord:
    return WorkflowRunRecord(
        id=row.id,
        complaint_id=row.complaint_id,
        run_number=row.run_number,
        run_kind=row.run_kind,
        execution_status=row.execution_status,
        graph_version=row.graph_version,
    )


class SqlWorkflowRunRepository:
    """Implements ``app.application.workflow_runs.ports.WorkflowRunRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._runs = TenantRepository(WorkflowRun, session, organization_id)

    def find(self, complaint_id: UUID, run_number: int) -> WorkflowRunRecord | None:
        row = self._session.scalars(
            self._runs.query().where(
                WorkflowRun.complaint_id == complaint_id, WorkflowRun.run_number == run_number
            )
        ).one_or_none()
        return None if row is None else _record(row)

    def start(
        self,
        complaint_id: UUID,
        run_number: int,
        kind: WorkflowRunKind,
        *,
        graph_version: str,
        execution_status: WorkflowExecutionStatus,
    ) -> WorkflowRunRecord:
        return _record(
            self._runs.add(
                WorkflowRun(
                    complaint_id=complaint_id,
                    run_number=run_number,
                    run_kind=kind,
                    graph_version=graph_version,
                    execution_status=execution_status,
                    started_at=datetime.now(UTC),
                )
            )
        )

    def finish(self, run_id: UUID, status: WorkflowExecutionStatus) -> None:
        row = self._runs.get(run_id)
        row.execution_status = status
        row.finished_at = datetime.now(UTC)
        self._session.flush()


class SqlWorkflowLeases:
    """Implements ``app.application.workflow_runs.ports.WorkflowLeases``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def check(self, fence: Fence) -> None:
        held = self._session.execute(
            select(WorkflowLease.fencing_token, WorkflowLease.owner)
            .where(
                WorkflowLease.organization_id == self._organization_id,
                WorkflowLease.id == fence.run_id,
            )
            # A takeover changes the row, so it waits until this transaction has ended.
            .with_for_update(read=True)
        ).one_or_none()
        if held is None or held.owner is None or held.fencing_token != fence.token:
            raise WorkflowLeaseLostError()
