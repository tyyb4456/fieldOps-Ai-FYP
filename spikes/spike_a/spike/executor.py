"""Handle one workflow event: dedupe → lock → match the pending interrupt → run → record.

The resume payload carries only the event id. Nodes read the decision from the database.
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from spike import faults
from spike.db import checkpoint_pool, tx
from spike.graph import build_graph
from spike.locks import LockBusy, make_lock

_graph: Any = None


def graph() -> Any:
    global _graph
    if _graph is None:
        _graph = build_graph(PostgresSaver(checkpoint_pool()))
    return _graph


def reset_graph() -> None:
    global _graph
    _graph = None


def _receipt(event_id: str) -> str | None:
    with tx() as c:
        row = c.execute("SELECT outcome FROM event_receipts WHERE event_id=%s", (event_id,)).fetchone()
    return row["outcome"] if row else None


def _finish(event_id: str, workflow_id: str, outcome: str, status: str | None) -> str:
    with tx() as c:
        c.execute(
            "INSERT INTO event_receipts (event_id, workflow_id, outcome) VALUES (%s,%s,%s) "
            "ON CONFLICT (event_id) DO NOTHING",
            (event_id, workflow_id, outcome),
        )
        if status:
            c.execute(
                "UPDATE workflows SET execution_status=%s, updated_at=clock_timestamp() WHERE id=%s",
                (status, workflow_id),
            )
    return outcome


def handle_event(envelope: dict[str, Any], lock_kind: str | None = None) -> str:
    if envelope.get("schema_version") != 1:
        raise ValueError("unsupported envelope version")  # permanent
    event_id, workflow_id, wake_key = (
        envelope["event_id"],
        envelope["workflow_id"],
        envelope["wake_key"],
    )

    # Cheap dedupe before taking the lock. The real guard is the wake_key match below.
    if (prior := _receipt(event_id)) is not None:
        return f"duplicate({prior})"

    with tx() as c:
        wf = c.execute(
            "SELECT w.*, cp.status AS complaint_status FROM workflows w "
            "JOIN complaints cp ON cp.id = w.complaint_id WHERE w.id=%s",
            (workflow_id,),
        ).fetchone()
    if wf is None:
        raise ValueError("unknown workflow")  # permanent
    if wf["complaint_status"] == "cancelled":
        return _finish(event_id, workflow_id, "ignored_cancelled", "cancelled")

    lock = make_lock(workflow_id, lock_kind)
    if not lock.acquire():
        raise LockBusy(workflow_id)
    try:
        if (prior := _receipt(event_id)) is not None:
            return f"duplicate({prior})"
        g = graph()
        config = {"configurable": {"thread_id": workflow_id}}
        snap = g.get_state(config)
        pending = [i.value.get("wake_key") for i in snap.interrupts]

        if not snap.values:
            if wake_key != "start":
                return _finish(event_id, workflow_id, "ignored_not_started", None)
            run_input: Any = {"workflow_id": workflow_id, "complaint_id": str(wf["complaint_id"])}
            outcome = "started"
        elif snap.next and not pending:
            # A run died mid-way (worker killed after the resume was consumed).
            # Continue from the last checkpoint; the consumed resume value is in the checkpoint.
            run_input, outcome = None, "recovered"
        elif wake_key in pending:
            # Payload is deliberately minimal; nodes must not trust it.
            run_input, outcome = Command(resume={"event_id": event_id}), "resumed"
        else:
            return _finish(event_id, workflow_id, "ignored_stale", None)

        with tx() as c:
            c.execute(
                "UPDATE workflows SET execution_status='running', updated_at=clock_timestamp() WHERE id=%s",
                (workflow_id,),
            )
        faults.point("executor_before_invoke")
        g.invoke(run_input, config, durability="sync")
        if lock.lost:
            # Someone may have taken over; we cannot claim this run as ours.
            raise LockBusy(f"lost lock on {workflow_id}")

        after = g.get_state(config)
        status = "waiting_for_human" if after.interrupts else ("completed" if not after.next else "running")
        return _finish(event_id, workflow_id, outcome, status)
    finally:
        lock.release()
