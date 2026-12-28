"""Workflow events through Celery, on the ``workflow`` queue (Doc 08 §8, §9).

The dispatcher sends the event as a small message (``WorkflowEnvelope``). The worker asks the
router which run the event is for and what kind it is, and the executor does the rest.

Every event of the lifecycle comes this way, so each has one consumer (ADR 0011, decision 30).
A run that started on the stand-in finishes on it: the router calls the stand-in's step for it
and gives the executor nothing (ADR 0011, decision 4).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, Self
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.ai.investigation.agent import AgentInvestigator
from app.ai.switches import Switches
from app.application.investigations.investigator import Investigator, PlainInvestigator
from app.application.knowledge.search import KnowledgeSearch
from app.application.workflow_runs.actor import workflow_actor
from app.application.workflow_runs.ports import RECOVER_EVENT
from app.application.workflow_runs.runs import (
    STAND_IN_VERSION,
    FindWorkflowRun,
    StartWorkflowRun,
)
from app.commands.workflow import STAND_IN_EVENTS, run_stand_in
from app.config import InvestigationModel, Settings
from app.domain.information_requests.enums import InformationRequestKind
from app.infrastructure.checkpointing.factory import Checkpoints
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.execution.retries import is_transient
from app.infrastructure.execution.store import SqlWorkflowStore
from app.infrastructure.knowledge.embedders import build_embedder
from app.infrastructure.knowledge.rerankers import build_reranker
from app.infrastructure.llm.models import build_chat_models
from app.infrastructure.observability.context import add_log_fields
from app.infrastructure.outbox.dispatcher import EventHandler, SavedEvent
from app.infrastructure.repositories.runs import SqlRunDirectory
from app.workflows.executor import (
    EventKind,
    Outcome,
    WorkflowDefinition,
    WorkflowEvent,
    WorkflowExecutor,
)
from app.workflows.lifecycle import (
    LIFECYCLE_VERSION,
    LifecycleGraph,
    info_key,
    review_key,
    work_key,
)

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


# Start a run.
START_EVENTS = frozenset({"ComplaintCreated", "ComplaintReopened"})
# Wake a run of the graph.
WAKE_EVENTS = frozenset(
    {
        "ComplaintApproved",
        "ComplaintRejected",
        "ComplaintCancelled",
        "InformationRequested",
        "InformationRequestAnswered",
        "InformationRequestCancelled",
        "AssignmentConfirmed",
        "AssignmentRejected",
        "AssignmentReleased",
        "CompletionSubmitted",
        "ReportAccepted",
    }
)
LIFECYCLE_EVENTS: frozenset[str] = (
    START_EVENTS | WAKE_EVENTS | STAND_IN_EVENTS | frozenset({RECOVER_EVENT})
)

_BY_REVIEW = frozenset(
    {"ComplaintApproved", "ComplaintRejected", "AssignmentConfirmed", "AssignmentRejected"}
)
_BY_WORK_ORDER = frozenset({"CompletionSubmitted", "AssignmentReleased", "ReportAccepted"})
_TECHNICIAN_QUESTIONS = frozenset(
    {InformationRequestKind.COMPLETION_DETAILS, InformationRequestKind.REPORT_CORRECTION}
)


def wake_key(event_type: str, ids: Mapping[str, Scalar]) -> str | None:
    """The key of the wait that this event ends (Doc 06 §6.2). None: it ends none."""

    def key(make: Callable[[str], str], name: str) -> str | None:
        value = ids.get(name)
        return None if value is None else make(str(value))

    kind = ids.get("kind")
    if event_type in _BY_REVIEW:
        return key(review_key, "review_id")
    if event_type in _BY_WORK_ORDER:
        return key(work_key, "work_order_id")
    if event_type == "InformationRequested":
        # Only the questions of an admin's decision; the workflow asks the others itself.
        if kind == InformationRequestKind.COMPLAINT_CLARIFICATION:
            return key(review_key, "review_id")
        if kind == InformationRequestKind.REPORT_CORRECTION:
            return key(work_key, "work_order_id")
        return None
    if event_type in ("InformationRequestAnswered", "InformationRequestCancelled"):
        if kind == InformationRequestKind.COMPLAINT_CLARIFICATION:
            return key(info_key, "information_request_id")
        if kind in _TECHNICIAN_QUESTIONS:
            return key(work_key, "work_order_id")
        # "Is it fixed?" comes after the run has ended (Doc 06 §5.4).
        return None
    return None


@dataclass(frozen=True, slots=True)
class LifecycleRouter:
    """Finds the run of the complaint, and starts one for a start event."""

    session_factory: sessionmaker[Session]
    event_types: frozenset[str] = LIFECYCLE_EVENTS
    graph_version: str = LIFECYCLE_VERSION

    def route(self, envelope: WorkflowEnvelope) -> WorkflowEvent | None:
        ids = envelope.ids
        if ids.get("complaint_id") is None:
            return None
        open_unit_of_work = unit_of_work_factory(self.session_factory)
        actor = workflow_actor(envelope.organization_id, request_id=envelope.correlation_id)
        complaint_id = UUID(str(ids["complaint_id"]))
        number = ids.get("run_number")
        is_start = envelope.event_type in START_EVENTS
        if is_start and number is None:
            # The first pass has no number in its event.
            number = 1
        run = FindWorkflowRun(open_unit_of_work).execute(
            actor, complaint_id, None if number is None else int(number)
        )
        if envelope.event_type == RECOVER_EVENT:
            # Runs of the stand-in have no checkpoint; the reconciler never sends them on.
            if run is None or run.graph_version == STAND_IN_VERSION:
                return None
            return self._event(envelope, run.id, EventKind.RECOVER)
        if run is not None and run.graph_version == STAND_IN_VERSION:
            run_stand_in(open_unit_of_work, _saved(envelope))
            return None
        if is_start:
            assert number is not None  # noqa: S101 - set above
            run_id = StartWorkflowRun(open_unit_of_work).execute(
                actor, complaint_id, int(number), graph_version=self.graph_version
            )
            if run_id is None:
                # This pass is already over.
                return None
            return self._event(envelope, run_id, EventKind.START)
        if run is None:
            return None
        if envelope.event_type == "ComplaintCancelled":
            return self._event(envelope, run.id, EventKind.CANCEL)
        key = wake_key(envelope.event_type, ids)
        if key is None:
            return None
        return self._event(envelope, run.id, EventKind.WAKE, wake_key=key)

    @staticmethod
    def _event(
        envelope: WorkflowEnvelope, run_id: UUID, kind: EventKind, *, wake_key: str | None = None
    ) -> WorkflowEvent:
        return WorkflowEvent(
            event_id=envelope.event_id,
            organization_id=envelope.organization_id,
            run_id=run_id,
            kind=kind,
            wake_key=wake_key,
            correlation_id=envelope.correlation_id,
        )


def _saved(envelope: WorkflowEnvelope) -> SavedEvent:
    """The event as the stand-in knows it. Its steps read only the IDs."""
    return SavedEvent(
        id=envelope.event_id,
        organization_id=envelope.organization_id,
        event_type=envelope.event_type,
        aggregate_id=envelope.aggregate_id,
        payload=dict(envelope.ids),
        correlation_id=envelope.correlation_id,
    )


def investigator(settings: Settings, session_factory: sessionmaker[Session]) -> Investigator:
    """``INVESTIGATION_MODEL`` chooses (ADR 0011 decision 7), and ``AGENTS_OFF`` and ``TOOLS_OFF``
    can turn the agent off (ADR 0016)."""
    is_on = Switches(settings.agents_off, settings.tools_off).investigates
    if settings.investigation_model is InvestigationModel.OFF or not is_on:
        return PlainInvestigator()
    return AgentInvestigator(
        models=build_chat_models(settings),
        retrieval=KnowledgeSearch(
            unit_of_work_factory(session_factory),
            build_embedder(settings),
            build_reranker(settings),
        ),
        tokens_used_today=SqlRunDirectory(session_factory).server_tokens_today,
        tokens_per_day=settings.llm_tokens_per_day,
    )


def lifecycle_definitions(
    session_factory: sessionmaker[Session], settings: Settings
) -> Mapping[str, WorkflowDefinition]:
    """The graphs that workers know, by version. A version stays while runs of it wait."""
    graph = LifecycleGraph(
        unit_of_work_factory(session_factory), investigator(settings, session_factory)
    )
    return {graph.version: graph}


def lifecycle_router(session_factory: sessionmaker[Session]) -> WorkflowRouter:
    return LifecycleRouter(session_factory)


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
        definitions: Mapping[str, WorkflowDefinition] | None = None,
        router: Callable[[sessionmaker[Session]], WorkflowRouter] = lifecycle_router,
    ) -> Self:
        checkpoints = Checkpoints(settings)
        executor = WorkflowExecutor(
            SqlWorkflowStore(session_factory, lease_seconds=settings.workflow_lease_seconds),
            checkpoints.saver,
            lifecycle_definitions(session_factory, settings)
            if definitions is None
            else definitions,
            is_transient=is_transient,
            step_limit=settings.workflow_step_limit,
        )
        return cls(executor, router(session_factory), checkpoints)

    def run(self, envelope: WorkflowEnvelope) -> Outcome | None:
        event = self.router.route(envelope)
        if event is None:
            # Nothing to do. That is said too, or it would look like an event that got lost.
            self.executor.nothing_to_do(envelope.organization_id, envelope.event_id)
            return None
        add_log_fields(workflow_id=event.run_id)
        if event.organization_id != envelope.organization_id:
            # Never tried again (Doc 08 §7).
            raise ValueError("the event belongs to another organization than its run")
        return self.executor.handle(event)


def direct_workflow_handlers(runtime: WorkflowRuntime) -> dict[str, EventHandler]:
    """By event type: the workflow in the dispatcher's own process, without Redis. For the
    local app, the demo, and tests. An error leaves the event for the dispatcher to try again."""

    def handle(event: SavedEvent) -> None:
        runtime.run(WorkflowEnvelope.of(event))

    return dict.fromkeys(runtime.router.event_types, handle)
