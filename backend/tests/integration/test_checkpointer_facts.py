"""What Spike A found about the checkpointer, checked again on the versions we use now
(langgraph 1.3.2, langgraph-checkpoint 4.4.0, langgraph-checkpoint-postgres 3.3.0).

If one of these tests fails after an upgrade, the rules in Doc 06 §8 and §14 need a new look.
"""

from collections.abc import Iterator
from typing import Any, NotRequired, TypedDict
from uuid import uuid4

import psycopg
import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg.rows import dict_row

from app.commands.__main__ import run as run_command
from app.config import Settings
from app.infrastructure.checkpointing.factory import Checkpoints, checkpoint_conninfo

pytestmark = pytest.mark.integration


class State(TypedDict):
    steps: NotRequired[list[str]]


class StateWithMore(State):
    # Added later, and optional, as Doc 06 §14 asks.
    priority: NotRequired[str]


def _step(name: str) -> Any:
    def step(state: State) -> dict[str, Any]:
        return {"steps": [*state.get("steps", []), name]}

    return step


def _wait(state: State) -> dict[str, Any]:
    interrupt({"wake_key": "review:1", "waiting": "human"})
    return {"steps": [*state.get("steps", []), "waited"]}


def _graph(saver: PostgresSaver, *, wait_name: str = "wait", schema: type = State) -> Any:
    graph: StateGraph[Any, Any, Any, Any] = StateGraph(schema)
    graph.add_node("first", _step("first"))
    graph.add_node(wait_name, _wait)
    graph.add_node("last", _step("last"))
    graph.add_edge(START, "first")
    graph.add_edge("first", wait_name)
    graph.add_edge(wait_name, "last")
    graph.add_edge("last", END)
    return graph.compile(checkpointer=saver)


@pytest.fixture
def saver(db_settings: Settings) -> Iterator[PostgresSaver]:
    checkpoints = Checkpoints(db_settings)
    yield checkpoints.saver()
    checkpoints.close()


def _waiting(saver: PostgresSaver) -> Any:
    config = {"configurable": {"thread_id": str(uuid4())}}
    _graph(saver).invoke({}, config, durability="sync")
    return config


def test_the_setup_command_can_run_again(db_settings: Settings) -> None:
    assert run_command(["setup-checkpointer"], settings=db_settings) == 0


def test_the_setup_cannot_run_inside_a_transaction(db_settings: Settings) -> None:
    """So it is a deploy step, and not part of a migration (ADR 0002)."""
    schema = f"probe_{uuid4().hex[:8]}"
    conninfo = checkpoint_conninfo(db_settings)
    with psycopg.connect(conninfo, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    try:
        with psycopg.connect(
            conninfo, options=f"-c search_path={schema}", row_factory=dict_row
        ) as connection:
            with pytest.raises(psycopg.errors.ActiveSqlTransaction):
                PostgresSaver(connection).setup()
            connection.rollback()
    finally:
        with psycopg.connect(conninfo, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")


def test_an_old_checkpoint_goes_on_with_a_new_optional_field(saver: PostgresSaver) -> None:
    config = _waiting(saver)

    newer = _graph(saver, schema=StateWithMore)
    newer.invoke(Command(resume={"event_id": "e"}), config, durability="sync")

    values = newer.get_state(config).values
    # Missing, not filled in: nodes read new fields with .get().
    assert "priority" not in values
    assert values["steps"] == ["first", "waited", "last"]


def test_a_renamed_waiting_node_ends_the_run_without_an_error(saver: PostgresSaver) -> None:
    """Why nodes that a run can wait in are never renamed (Doc 06 §14)."""
    config = _waiting(saver)

    renamed = _graph(saver, wait_name="await_review")
    renamed.invoke(Command(resume={"event_id": "e"}), config, durability="sync")

    after = renamed.get_state(config)
    assert (after.next, after.interrupts) == ((), ())
    assert "last" not in after.values["steps"]


def test_a_waiting_node_runs_again_when_it_wakes(saver: PostgresSaver) -> None:
    """Doc 06 §6.2: so nothing before the interrupt may have an effect twice."""
    config = _waiting(saver)
    graph = _graph(saver)

    snapshot = graph.get_state(config)
    assert snapshot.next == ("wait",)
    assert [waiting.value["wake_key"] for waiting in snapshot.interrupts] == ["review:1"]

    graph.invoke(Command(resume={"event_id": "e"}), config, durability="sync")
    assert graph.get_state(config).values["steps"] == ["first", "waited", "last"]
