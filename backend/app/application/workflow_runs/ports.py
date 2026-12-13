"""Persistence of workflow runs (Doc 03 §8, §4.18)."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkflowRunRecord:
    id: UUID
    complaint_id: UUID
    run_number: int
    run_kind: WorkflowRunKind
    execution_status: WorkflowExecutionStatus


class WorkflowRunRepository(Protocol):
    """The caller has read the complaint, which checks who may see it."""

    def find(self, complaint_id: UUID, run_number: int) -> WorkflowRunRecord | None: ...

    def start(
        self, complaint_id: UUID, run_number: int, kind: WorkflowRunKind, *, graph_version: str
    ) -> WorkflowRunRecord: ...

    def finish(self, run_id: UUID, status: WorkflowExecutionStatus) -> None: ...
