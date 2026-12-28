"""One event, one bounded run of a graph (Doc 06 §13, ADR 0002).

Per event: skip it if it has a receipt; take the run's lease; read the checkpoint; then do
exactly one of these, and save the result as the event's receipt:

| Checkpoint | Action | Outcome |
|---|---|---|
| empty, and this is the start event | ``invoke(first input)`` | ``started`` |
| a next step, no interrupt waiting (a run died on the way) | ``invoke(None)`` | ``recovered`` |
| an interrupt waits with the event's wake key | ``invoke(Command(resume=...))`` | ``resumed`` |
| an interrupt waits, and the event cancels | ``invoke(Command(resume=...))`` | ``resumed`` |
| a recover event (the reconciler or an operator) | see below | ``recovered`` |
| anything else | nothing | ``ignored_...`` |

A recover event starts a run whose checkpoint is empty, continues one with a next step, wakes one
that waits (its node looks in the database again), and saves where an ended graph stands.

The resume value carries only the event's ID. A node reads the decision from the database.
Every run is written with ``durability="sync"``: in the background, a killed worker could lose
a step that already had an effect. The graph runs in the worker, never in the API.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot

from app.application.workflow_runs.ports import Fence
from app.common.exceptions import AppError, WorkflowLeaseLostError
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.workflows.ports import RunInfo, RunProgress, WorkflowStore

logger = logging.getLogger(__name__)


class EventKind(StrEnum):
    # Starts the run, once.
    START = "start"
    # Wakes an interrupt with the same key.
    WAKE = "wake"
    # Sends a stalled run on, whatever its checkpoint shows (the reconciler and the operator's
    # ``workflows recover``, Doc 08 §15): it starts a run that never began, continues one that
    # died on the way, wakes one that waits so that its node looks in the database again, and
    # saves where a finished one stands.
    RECOVER = "recover"
    # The complaint was cancelled: wakes whatever the run waits for, and the node that wakes
    # sees the cancelled complaint and ends the run (Doc 06 §15).
    CANCEL = "cancel"


class Outcome(StrEnum):
    STARTED = "started"
    RESUMED = "resumed"
    RECOVERED = "recovered"
    DUPLICATE = "duplicate"
    IGNORED_STALE = "ignored_stale"
    IGNORED_NOT_STARTED = "ignored_not_started"
    IGNORED_CANCELLED = "ignored_cancelled"
    IGNORED_FINISHED = "ignored_finished"


class Waiting(StrEnum):
    """What an interrupt waits for. It decides the run's status."""

    HUMAN = "human"
    EXTERNAL = "external"


def wait_value(wake_key: str, waiting: Waiting) -> dict[str, str]:
    """What a node gives to ``interrupt()``."""
    return {"wake_key": wake_key, "waiting": waiting}


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkflowEvent:
    event_id: UUID
    organization_id: UUID
    run_id: UUID
    kind: EventKind
    wake_key: str | None = None
    correlation_id: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkflowContext:
    """What every node gets besides the state. It is never saved in a checkpoint."""

    run: RunInfo
    fence: Fence
    event_id: UUID
    correlation_id: str | None


class WorkflowDefinition(Protocol):
    """One version of one graph. Its nodes never decide rights or business rules: they call use
    cases."""

    @property
    def version(self) -> str: ...

    def build(
        self, checkpointer: BaseCheckpointSaver[Any]
    ) -> CompiledStateGraph[Any, WorkflowContext, Any, Any]: ...

    def first_input(self, run: RunInfo) -> dict[str, Any]: ...

    def stage(self, values: Mapping[str, Any]) -> str | None: ...

    def final_status(self, values: Mapping[str, Any]) -> WorkflowExecutionStatus:
        """When the graph has reached its end."""
        ...


class UnknownGraphVersionError(AppError):
    """A run started with a graph that this worker does not have. Never rename or remove a
    version while runs of it wait (Doc 06 §14)."""

    default_code = "UNKNOWN_GRAPH_VERSION"


class WorkflowRunNotFoundError(AppError):
    default_code = "WORKFLOW_RUN_NOT_FOUND"


_FINISHED = (WorkflowExecutionStatus.COMPLETED, WorkflowExecutionStatus.FAILED)
# A row in these says the run should move by itself, so it may be behind its checkpoint.
_MOVING = (WorkflowExecutionStatus.PENDING, WorkflowExecutionStatus.RUNNING)


def _unfinished(snapshot: StateSnapshot) -> bool:
    """Whether the graph has more to do. Not only ``next``: when a step's writes were saved
    but the checkpoint after them was not (the checkpointer went away in between), LangGraph
    shows that step's writes in the values, no ``next``, and the step among the ``tasks``. Such
    a graph looks ended, but it goes on from those writes when it is run again."""
    return bool(snapshot.next or snapshot.tasks)


def error_code(error: BaseException) -> str:
    """Only the kind of error: a message could contain customer data."""
    return error.code if isinstance(error, AppError) else type(error).__name__


class WorkflowExecutor:
    def __init__(
        self,
        store: WorkflowStore,
        checkpointer: Callable[[], BaseCheckpointSaver[Any]],
        definitions: Mapping[str, WorkflowDefinition],
        *,
        is_transient: Callable[[BaseException], bool],
        step_limit: int,
    ) -> None:
        self._store = store
        self._checkpointer = checkpointer
        self._definitions = definitions
        self._is_transient = is_transient
        self._step_limit = step_limit
        self._graphs: dict[tuple[str, int], CompiledStateGraph[Any, WorkflowContext, Any, Any]] = {}

    def _graph(
        self, definition: WorkflowDefinition
    ) -> CompiledStateGraph[Any, WorkflowContext, Any, Any]:
        saver = self._checkpointer()
        # A new process has a new saver, and its graph must use it.
        key = (definition.version, id(saver))
        if key not in self._graphs:
            self._graphs[key] = definition.build(saver)
        return self._graphs[key]

    def nothing_to_do(self, organization_id: UUID, event_id: UUID) -> None:
        """No run waits for this event."""
        self._store.ignore(organization_id, event_id)

    def handle(self, event: WorkflowEvent) -> Outcome:
        outcome = self._handle(event)
        logger.info(
            "workflow event handled",
            extra={
                "event_id": str(event.event_id),
                "workflow_id": str(event.run_id),
                "kind": event.kind,
                "outcome": outcome,
            },
        )
        return outcome

    def _handle(self, event: WorkflowEvent) -> Outcome:
        organization_id = event.organization_id
        run = self._store.run(organization_id, event.run_id)
        if run is None:
            raise WorkflowRunNotFoundError()
        if self._store.handled(organization_id, event.event_id):
            return Outcome.DUPLICATE
        if run.execution_status is WorkflowExecutionStatus.CANCELLED:
            self._store.ignore(organization_id, event.event_id)
            return Outcome.IGNORED_CANCELLED
        if run.execution_status in _FINISHED:
            self._store.ignore(organization_id, event.event_id)
            return Outcome.IGNORED_FINISHED
        definition = self._definitions.get(run.graph_version or "")
        if definition is None:
            raise UnknownGraphVersionError(details={"graph_version": run.graph_version})

        with self._store.hold(organization_id, run.id) as held:
            # Another worker may have done it while this one waited for the lease.
            if self._store.handled(organization_id, event.event_id):
                return Outcome.DUPLICATE
            graph = self._graph(definition)
            config: Any = {
                "configurable": {"thread_id": str(run.id)},
                "recursion_limit": self._step_limit,
            }
            snapshot = graph.get_state(config)
            pending = {
                str(waiting.value.get("wake_key"))
                for waiting in snapshot.interrupts
                if isinstance(waiting.value, Mapping)
            }
            recover = event.kind is EventKind.RECOVER
            run_input: Any
            invoke = True
            if not snapshot.values and not snapshot.next:
                if event.kind is not EventKind.START and not recover:
                    self._store.ignore(organization_id, event.event_id)
                    return Outcome.IGNORED_NOT_STARTED
                # A recover: the start event was lost, or its worker died before the first
                # checkpoint. The first input depends only on the run.
                run_input = definition.first_input(run)
                outcome = Outcome.RECOVERED if recover else Outcome.STARTED
            elif _unfinished(snapshot) and not snapshot.interrupts:
                # Whatever the event is: the run continues from its last checkpoint, and the
                # node that waits for this event finds its result in the database.
                run_input, outcome = None, Outcome.RECOVERED
            elif (
                (event.kind is EventKind.WAKE and event.wake_key in pending)
                or (event.kind is EventKind.CANCEL and pending)
                or (recover and pending)
            ):
                # A waiting node runs again and reads the database: it goes on when its answer
                # is there, and waits again when it is not (Doc 06 §6.2).
                run_input = Command(resume={"event_id": str(event.event_id)})
                outcome = Outcome.RECOVERED if recover else Outcome.RESUMED
            elif recover:
                # The graph has ended, but its worker died before it said so.
                run_input, outcome, invoke = None, Outcome.RECOVERED, False
            elif run.execution_status in _MOVING:
                # The event has nothing to do, but the run's row is behind its checkpoint: an
                # earlier try moved the graph on and failed before it saved that (for example
                # when LangGraph raised a checkpoint error at the end of the run). Save where it
                # stands now, with the receipt.
                self._store.record(
                    held,
                    organization_id,
                    event.event_id,
                    self._progress(graph, config, definition),
                )
                return Outcome.IGNORED_STALE
            else:
                self._store.ignore(organization_id, event.event_id)
                return Outcome.IGNORED_STALE

            if invoke:
                self._store.begin(held)
                context = WorkflowContext(
                    run=run,
                    fence=held.fence,
                    event_id=event.event_id,
                    correlation_id=event.correlation_id,
                )
                try:
                    graph.invoke(run_input, config, context=context, durability="sync")
                except Exception as error:
                    if not self._is_transient(error) and not held.lost:
                        self._store.fail(held, error_code(error))
                    raise
            if held.lost:
                # Somebody took the run over. What this worker did is in the checkpoint, and the
                # use cases refused anything after the takeover.
                raise WorkflowLeaseLostError()
            self._store.record(
                held, organization_id, event.event_id, self._progress(graph, config, definition)
            )
            return outcome

    @staticmethod
    def _progress(
        graph: CompiledStateGraph[Any, WorkflowContext, Any, Any],
        config: Any,
        definition: WorkflowDefinition,
    ) -> RunProgress:
        after = graph.get_state(config)
        stage = definition.stage(after.values)
        for waiting in after.interrupts:
            if isinstance(waiting.value, Mapping):
                kind = waiting.value.get("waiting")
                return RunProgress(
                    status=WorkflowExecutionStatus.WAITING_FOR_HUMAN
                    if kind == Waiting.HUMAN
                    else WorkflowExecutionStatus.WAITING_FOR_EXTERNAL_INPUT,
                    stage=stage,
                    waiting_for=str(waiting.value.get("wake_key")),
                )
        if not _unfinished(after):
            return RunProgress(
                status=definition.final_status(after.values), stage=stage, waiting_for=None
            )
        return RunProgress(status=WorkflowExecutionStatus.RUNNING, stage=stage, waiting_for=None)
