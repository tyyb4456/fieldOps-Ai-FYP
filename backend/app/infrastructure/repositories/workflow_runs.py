"""Workflow runs of complaints."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.application.workflow_runs.ports import WorkflowRunRecord
from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind
from app.infrastructure.database.models import WorkflowRun
from app.infrastructure.repositories.base import TenantRepository


def _record(row: WorkflowRun) -> WorkflowRunRecord:
    return WorkflowRunRecord(
        id=row.id,
        complaint_id=row.complaint_id,
        run_number=row.run_number,
        run_kind=row.run_kind,
        execution_status=row.execution_status,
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
        self, complaint_id: UUID, run_number: int, kind: WorkflowRunKind, *, graph_version: str
    ) -> WorkflowRunRecord:
        return _record(
            self._runs.add(
                WorkflowRun(
                    complaint_id=complaint_id,
                    run_number=run_number,
                    run_kind=kind,
                    graph_version=graph_version,
                    execution_status=WorkflowExecutionStatus.RUNNING,
                    started_at=datetime.now(UTC),
                )
            )
        )

    def finish(self, run_id: UUID, status: WorkflowExecutionStatus) -> None:
        row = self._runs.get(run_id)
        row.execution_status = status
        row.finished_at = datetime.now(UTC)
        self._session.flush()
