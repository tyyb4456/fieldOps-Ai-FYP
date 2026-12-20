"""Persistence of workflow runs (Doc 03 §8, §4.18)."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.domain.workflows.enums import WorkflowExecutionStatus, WorkflowRunKind

# Sends a stalled run on (Doc 08 §15). The reconciler and ``workflows recover`` write it, with
# ``complaint_id``, ``run_id``, and ``run_number``.
RECOVER_EVENT = "WorkflowRecover"


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkflowRunRecord:
    id: UUID
    complaint_id: UUID
    run_number: int
    run_kind: WorkflowRunKind
    execution_status: WorkflowExecutionStatus
    graph_version: str | None = None


@dataclass(frozen=True, slots=True)
class Fence:
    """Proof that the workflow holds the lease of a run (Doc 06 §13, Doc 08 §10.2)."""

    run_id: UUID
    token: int


class WorkflowLeases(Protocol):
    def check(self, fence: Fence) -> None:
        """Raises ``WorkflowLeaseLostError`` unless the run's lease still has this token.

        The lease row stays share-locked until the transaction ends, so nobody can take the lease
        over before this transaction is committed. Call it after the complaint is locked, to keep
        the lock order (ADR 0006, decision 19).
        """
        ...


class WorkflowRunRepository(Protocol):
    """The caller has read the complaint, which checks who may see it."""

    def find(self, complaint_id: UUID, run_number: int) -> WorkflowRunRecord | None: ...

    def start(
        self,
        complaint_id: UUID,
        run_number: int,
        kind: WorkflowRunKind,
        *,
        graph_version: str,
        execution_status: WorkflowExecutionStatus,
    ) -> WorkflowRunRecord: ...

    def finish(self, run_id: UUID, status: WorkflowExecutionStatus) -> None: ...
