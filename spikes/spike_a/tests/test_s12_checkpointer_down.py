"""Scenario 12 — Checkpoint database briefly unreachable: the run fails cleanly, is retried, no corruption."""

import time

from spike import faults, settings
from tests.conftest import node_count, q, q1, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait, wait_assignment_review


def _env(proxy):
    return {"SPIKE_CHECKPOINT_DSN": settings.dsn(port=proxy.port).replace("localhost", "127.0.0.1")}


def test_outage_mid_node(procs, proxy_factory):
    pg = proxy_factory("localhost", settings.PG_PORT)
    procs.dispatcher()
    procs.worker(_env(pg))  # only the worker's checkpointer goes through the proxy
    c = start_and_wait()

    faults.arm("before_work_order", "sleep", 2.0)
    d = decide(c["complaint_id"], "approved")
    wait_until(lambda: node_count(c["workflow_id"], "create_work_order") == 1, 30, "node started")
    pg.cut()  # checkpointer gone while the node runs; its checkpoint write will fail
    wait_until(
        lambda: q1("SELECT count(*) FROM task_runs WHERE event_id=%s AND status='retry'", d["event_id"]) >= 2,
        40,
        "retries while down",
    )
    errors = [r["detail"] for r in q("SELECT detail FROM task_runs WHERE status='retry'")]
    print("errors while down:", errors[:3])
    assert len(effects("work_order")) == 1  # the side effect committed (domain DB is up)
    assert q1("SELECT count(*) FROM review_requests WHERE kind='assignment'") == 0  # no false progress

    time.sleep(1)
    pg.restore()
    wait_until(lambda: q("SELECT 1 FROM event_receipts WHERE event_id=%s", d["event_id"]), 60, "receipt")
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")

    assert len(q("SELECT * FROM work_orders")) == 1
    assert node_count(c["workflow_id"], "load_decision") == 1  # last good checkpoint was after it
    # Graph state is coherent: waiting exactly once, at the assignment interrupt.
    from spike import executor

    snap = executor.graph().get_state({"configurable": {"thread_id": str(c["workflow_id"])}})
    assert [i.value["waiting_for"] for i in snap.interrupts] == ["assignment"]
    print("receipt:", q1("SELECT outcome FROM event_receipts WHERE event_id=%s", d["event_id"]))


def test_outage_when_event_arrives(procs, proxy_factory):
    pg = proxy_factory("localhost", settings.PG_PORT)
    procs.dispatcher()
    procs.worker(_env(pg))
    c = start_and_wait()
    pg.cut()
    d = decide(c["complaint_id"], "approved")
    wait_until(
        lambda: q1("SELECT count(*) FROM task_runs WHERE event_id=%s AND status='retry'", d["event_id"]) >= 1,
        30,
    )
    assert node_count(c["workflow_id"], "load_decision") == 0
    pg.restore()
    wait_until(lambda: q("SELECT 1 FROM event_receipts WHERE event_id=%s", d["event_id"]), 60, "receipt")
    assert q1("SELECT outcome FROM event_receipts WHERE event_id=%s", d["event_id"]) == "resumed"
