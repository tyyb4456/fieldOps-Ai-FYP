"""Facts to confirm and pin (Doc 12 Phase 0.5): checkpointer setup, schema changes on old checkpoints."""

from typing import Any, NotRequired

import psycopg
import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from spike import db, executor, settings
from spike import graph as g
from spike import usecases as uc
from tests.conftest import q1

# ---------------------------------------------------------------- checkpointer setup


def test_checkpointer_tables_live_in_dedicated_schema():
    rows = q1(
        "SELECT array_agg(table_schema || '.' || table_name ORDER BY table_name) FROM information_schema.tables "
        "WHERE table_name LIKE 'checkpoint%%'"
    )
    assert set(rows) == {
        "langgraph.checkpoint_blobs",
        "langgraph.checkpoint_migrations",
        "langgraph.checkpoint_writes",
        "langgraph.checkpoints",
    }
    print("checkpoint migration version:", q1("SELECT max(v) FROM langgraph.checkpoint_migrations"))


def test_setup_is_idempotent():
    PostgresSaver(db.checkpoint_pool()).setup()
    PostgresSaver(db.checkpoint_pool()).setup()


def test_setup_cannot_run_inside_a_transaction():
    """So Alembic cannot simply call setup() inside its migration transaction."""
    with psycopg.connect(
        settings.DOMAIN_DSN, options="-c search_path=lg_tx_probe", row_factory=psycopg.rows.dict_row
    ) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS lg_tx_probe")
        with pytest.raises(psycopg.errors.ActiveSqlTransaction):
            PostgresSaver(conn).setup()  # type: ignore[arg-type]
        conn.rollback()
    with psycopg.connect(settings.DOMAIN_DSN, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS lg_tx_probe CASCADE")


# ---------------------------------------------------------------- state schema changes


def _waiting_thread():
    c = uc.create_complaint()
    executor.handle_event(q1("SELECT payload FROM outbox WHERE event_id=%s", c["event_id"]))
    uc.decide_review(c["review_id"], "approved", expected_version=1)
    return c, {"configurable": {"thread_id": str(c["workflow_id"])}}


class StateV2(g.State):
    priority: NotRequired[str]  # new optional field


def test_old_checkpoint_resumes_with_new_optional_field():
    _c, cfg = _waiting_thread()
    v2 = g.build_graph(PostgresSaver(db.checkpoint_pool()), state_schema=StateV2)
    v2.invoke(Command(resume={}), cfg, durability="sync")
    values = v2.get_state(cfg).values
    assert "priority" not in values  # absent, not defaulted: nodes must use .get()
    assert values["work_order_id"]


def test_new_required_field_read_with_brackets_breaks_old_checkpoint():
    _c, cfg = _waiting_thread()
    saver = PostgresSaver(db.checkpoint_pool())

    def load_decision_v2(s: dict[str, Any]) -> dict[str, Any]:
        return {"route": s["priority"]}  # assumes the new field exists

    sg = StateGraph(StateV2)
    for name in ("load_context", "verify_review", "await_decision"):
        sg.add_node(name, getattr(g, name))
    sg.add_node("load_decision", load_decision_v2)
    sg.add_edge(START, "load_context")
    sg.add_edge("load_context", "verify_review")
    sg.add_edge("verify_review", "await_decision")
    sg.add_edge("await_decision", "load_decision")
    sg.add_edge("load_decision", END)
    with pytest.raises(KeyError):
        sg.compile(checkpointer=saver).invoke(Command(resume={}), cfg, durability="sync")


def test_renamed_waiting_node_strands_old_checkpoint():
    """If the node a thread is waiting in is renamed/removed, resume does not run it."""
    _c, cfg = _waiting_thread()
    saver = PostgresSaver(db.checkpoint_pool())

    def await_decision_renamed(s: dict[str, Any]) -> dict[str, Any]:
        interrupt({"wake_key": "x"})
        return {}

    sg = StateGraph(g.State)
    sg.add_node("load_context", g.load_context)
    sg.add_node("verify_review", g.verify_review)
    sg.add_node("await_complaint_decision", await_decision_renamed)  # renamed
    sg.add_edge(START, "load_context")
    sg.add_edge("load_context", "verify_review")
    sg.add_edge("verify_review", "await_complaint_decision")
    sg.add_edge("await_complaint_decision", END)
    graph = sg.compile(checkpointer=saver)
    outcome: str
    try:
        graph.invoke(Command(resume={}), cfg, durability="sync")
        snap = graph.get_state(cfg)
        outcome = f"no error; next={snap.next}; interrupts={len(snap.interrupts)}"
    except Exception as exc:  # noqa: BLE001 - record whatever this version does
        outcome = f"{type(exc).__name__}: {exc}"
    print("renamed node on resume ->", outcome)
    # Pinned behavior (langgraph 1.3.2): the thread silently ENDS. It looks "completed".
    # Rule: never rename/remove a node that threads can be waiting in; store a graph
    # version per workflow and refuse to resume on a mismatch.
    assert outcome == "no error; next=(); interrupts=0"
    assert q1("SELECT count(*) FROM work_orders") == 0
