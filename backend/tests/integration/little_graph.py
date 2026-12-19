"""A small graph with the real shape, for the tests of the running of workflows (Phase 7).

A step with an effect, a wait for a person that looks first, and a last step with an effect.
"""

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, NotRequired, TypedDict
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from sqlalchemy.orm import Session, sessionmaker

from app.application.workflow_runs.actor import workflow_actor
from app.common.exceptions import ServiceUnavailableError
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.workflows.executor import Waiting, WorkflowContext, wait_value
from app.workflows.ports import RunInfo

Factory = sessionmaker[Session]
VERSION = "test-1"


@dataclass
class Script:
    """What the graph does and did, by run. Stands for the database of the business."""

    steps: dict[str, list[str]] = field(default_factory=dict)
    decided: set[str] = field(default_factory=set)
    # Fails once in the last step: "passing" or "permanent".
    fail_once: dict[str, str] = field(default_factory=dict)
    # The first step waits for this before it goes on.
    hold: dict[str, threading.Event] = field(default_factory=dict)
    entered: dict[str, threading.Event] = field(default_factory=dict)

    def ran(self, run_id: UUID) -> list[str]:
        return self.steps.get(str(run_id), [])


class State(TypedDict):
    run_id: str
    decided: NotRequired[bool]
    done: NotRequired[bool]


def _effect(factory: Factory, context: WorkflowContext, action: str) -> None:
    """A write of the workflow, only while it holds the lease, as the use cases do."""
    actor = workflow_actor(context.run.organization_id)
    with SqlUnitOfWork(factory, actor) as uow:
        uow.leases.check(context.fence)
        uow.audit.record(action=action, resource_type="workflow_run", resource_id=context.run.id)
        uow.commit()


@dataclass
class LittleGraph:
    """Implements ``WorkflowDefinition``."""

    factory: Factory
    script: Script
    version: str = VERSION

    def build(
        self, checkpointer: BaseCheckpointSaver[Any]
    ) -> CompiledStateGraph[Any, WorkflowContext, Any, Any]:
        script, factory = self.script, self.factory

        def prepare(state: State, runtime: Runtime[WorkflowContext]) -> dict[str, Any]:
            run_id = state["run_id"]
            script.steps.setdefault(run_id, []).append("prepare")
            if run_id in script.hold:
                script.entered[run_id].set()
                script.hold[run_id].wait(30)
            _effect(factory, runtime.context, "test.prepared")
            return {}

        def wait(state: State) -> dict[str, Any]:
            run_id = state["run_id"]
            script.steps.setdefault(run_id, []).append("wait")
            # Looks first, and waits only when there is nothing yet (ADR 0002).
            if run_id not in script.decided:
                interrupt(wait_value(f"review:{run_id}", Waiting.HUMAN))
            return {"decided": True}

        def finish(state: State, runtime: Runtime[WorkflowContext]) -> dict[str, Any]:
            run_id = state["run_id"]
            script.steps.setdefault(run_id, []).append("finish")
            failure = script.fail_once.pop(run_id, None)
            _effect(factory, runtime.context, "test.finished")
            if failure == "passing":
                raise ServiceUnavailableError()
            if failure == "permanent":
                raise ValueError("a bug")
            return {"done": True}

        graph = StateGraph(State, context_schema=WorkflowContext)
        graph.add_node("prepare", prepare)
        graph.add_node("wait", wait)
        graph.add_node("finish", finish)
        graph.add_edge(START, "prepare")
        graph.add_edge("prepare", "wait")
        graph.add_edge("wait", "finish")
        graph.add_edge("finish", END)
        return graph.compile(checkpointer=checkpointer)

    def first_input(self, run: RunInfo) -> dict[str, Any]:
        return {"run_id": str(run.id)}

    def stage(self, values: Mapping[str, Any]) -> str | None:
        return "finished" if values.get("done") else "review"

    def final_status(self, values: Mapping[str, Any]) -> WorkflowExecutionStatus:
        return WorkflowExecutionStatus.COMPLETED
