"""What the executor needs from the database, without knowing it (Doc 06 §13)."""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.application.workflow_runs.ports import Fence
from app.domain.workflows.enums import WorkflowExecutionStatus

# The name of the workflow in ``event_receipts``.
RECEIPT_CONSUMER = "workflow"


@dataclass(frozen=True, slots=True, kw_only=True)
class RunInfo:
    id: UUID
    organization_id: UUID
    complaint_id: UUID
    run_number: int
    graph_version: str | None
    execution_status: WorkflowExecutionStatus


class Held(Protocol):
    """A lease that is held now."""

    @property
    def fence(self) -> Fence: ...

    @property
    def lost(self) -> bool: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class RunProgress:
    """Where the run is after a task, for people and for the reconciler. The checkpoint
    decides, not this."""

    status: WorkflowExecutionStatus
    stage: str | None
    waiting_for: str | None


class WorkflowStore(Protocol):
    def run(self, organization_id: UUID, run_id: UUID) -> RunInfo | None: ...

    def handled(self, organization_id: UUID, event_id: UUID) -> bool:
        """The event has a receipt of the workflow."""
        ...

    def hold(self, organization_id: UUID, run_id: UUID) -> AbstractContextManager[Held]:
        """Raises ``WorkflowBusyError`` while another worker holds the run."""
        ...

    def begin(self, held: Held) -> None:
        """The run is ``running`` now."""
        ...

    def record(
        self, held: Held, organization_id: UUID, event_id: UUID, progress: RunProgress
    ) -> None:
        """The receipt and the run's progress, in one transaction, only while the lease is ours.
        Raises ``WorkflowLeaseLostError`` otherwise."""
        ...

    def ignore(self, organization_id: UUID, event_id: UUID) -> None:
        """A receipt only: the event had nothing to do."""
        ...

    def fail(self, held: Held, error_code: str) -> None:
        """The run stopped on an error that trying again would not change."""
        ...
