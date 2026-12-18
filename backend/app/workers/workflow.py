"""Workflow events through Celery, on the ``workflow`` queue (Doc 08 §8, §9).

The dispatcher sends the event as a small message (``WorkflowEnvelope``). The worker asks the
router which run the event is for and what kind it is, and the executor does the rest. Until
the lifecycle graph exists (Phase 7, Part B), no event type goes this way.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, Self
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.infrastructure.checkpointing.factory import Checkpoints
from app.infrastructure.execution.retries import is_transient
from app.infrastructure.execution.store import SqlWorkflowStore
from app.infrastructure.outbox.dispatcher import SavedEvent
from app.workflows.executor import Outcome, WorkflowDefinition, WorkflowEvent, WorkflowExecutor

WORKFLOW_TASK = "workflow.run_event"
WORKFLOW_ENVELOPE_VERSION = 1

Scalar = str | int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkflowEnvelope:
    """IDs only. The worker loads the records itself and checks the organization."""

    event_id: UUID
    organization_id: UUID
    event_type: str
    aggregate_id: UUID
    # The event's payload, which holds only IDs and small values (Doc 08 §7).
    ids: Mapping[str, Scalar] = field(default_factory=dict)
    correlation_id: str | None = None

    @classmethod
    def of(cls, event: SavedEvent) -> Self:
        return cls(
            event_id=event.id,
            organization_id=event.organization_id,
            event_type=event.event_type,
            aggregate_id=event.aggregate_id,
            ids={
                name: value
                for name, value in event.payload.items()
                if value is None or isinstance(value, str | int)
            },
            correlation_id=event.correlation_id,
        )

    def to_message(self) -> dict[str, Any]:
        return {
            "version": WORKFLOW_ENVELOPE_VERSION,
            "event_id": str(self.event_id),
            "organization_id": str(self.organization_id),
            "event_type": self.event_type,
            "aggregate_id": str(self.aggregate_id),
            "ids": dict(self.ids),
            "correlation_id": self.correlation_id,
        }

    @classmethod
    def from_message(cls, message: Mapping[str, Any]) -> Self:
        if message.get("version") != WORKFLOW_ENVELOPE_VERSION:
            raise ValueError("this worker does not know this version of the message")
        return cls(
            event_id=UUID(message["event_id"]),
            organization_id=UUID(message["organization_id"]),
            event_type=str(message["event_type"]),
            aggregate_id=UUID(message["aggregate_id"]),
            ids=dict(message.get("ids") or {}),
            correlation_id=message.get("correlation_id"),
        )


class WorkflowRouter(Protocol):
    """Which run an event is for, and whether it starts, wakes, or continues it."""

    @property
    def event_types(self) -> frozenset[str]: ...

    def route(self, envelope: WorkflowEnvelope) -> WorkflowEvent | None:
        """None: the event concerns no run, so there is nothing to do."""
        ...


@dataclass(frozen=True, slots=True)
class NoWorkflowEvents:
    """Until the lifecycle graph exists."""

    event_types: frozenset[str] = frozenset()

    def route(self, envelope: WorkflowEnvelope) -> WorkflowEvent | None:
        return None


# The graphs that workers know, by version. Part B adds the lifecycle graph.
DEFINITIONS: Mapping[str, WorkflowDefinition] = {}


def lifecycle_router(session_factory: sessionmaker[Session]) -> WorkflowRouter:
    return NoWorkflowEvents()


@dataclass(frozen=True, slots=True)
class WorkflowRuntime:
    executor: WorkflowExecutor
    router: WorkflowRouter
    checkpoints: Checkpoints

    @classmethod
    def build(
        cls,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        definitions: Mapping[str, WorkflowDefinition] = DEFINITIONS,
        router: Callable[[sessionmaker[Session]], WorkflowRouter] = lifecycle_router,
    ) -> Self:
        checkpoints = Checkpoints(settings)
        executor = WorkflowExecutor(
            SqlWorkflowStore(session_factory, lease_seconds=settings.workflow_lease_seconds),
            checkpoints.saver,
            definitions,
            is_transient=is_transient,
            step_limit=settings.workflow_step_limit,
        )
        return cls(executor, router(session_factory), checkpoints)

    def run(self, envelope: WorkflowEnvelope) -> Outcome | None:
        event = self.router.route(envelope)
        if event is None:
            return None
        if event.organization_id != envelope.organization_id:
            # Never tried again (Doc 08 §7).
            raise ValueError("the event belongs to another organization than its run")
        return self.executor.handle(event)
