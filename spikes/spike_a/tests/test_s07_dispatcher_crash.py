"""Scenario 7 — Dispatcher crashes after publish, before marking dispatched: duplicate publish is safe."""

from spike import faults
from tests.conftest import node_count, q, q1, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait, wait_assignment_review


def test_crash_between_publish_and_mark(procs):
    d1 = procs.dispatcher()
    procs.worker()
    c = start_and_wait()

    faults.arm("dispatcher_after_publish", "exit")
    d = decide(c["complaint_id"], "approved")
    d1.wait(timeout=30)
    assert d1.returncode != 0
    row = q("SELECT * FROM outbox WHERE event_id=%s", d["event_id"])[0]
    assert row["status"] == "pending" and row["claimed_by"]  # published but not marked

    # The first copy is already in Redis and runs.
    wait_assignment_review(c["complaint_id"], "assignment", 1)

    procs.dispatcher()  # restart: re-claims after the claim lease expires, publishes again
    wait_until(lambda: q1("SELECT status FROM outbox WHERE event_id=%s", d["event_id"]) == "dispatched", 30)
    wait_until(
        lambda: q1("SELECT count(*) FROM task_runs WHERE event_id=%s AND status='done'", d["event_id"]) == 2,
        30,
    )
    details = sorted(r["detail"] for r in q("SELECT detail FROM task_runs WHERE event_id=%s", d["event_id"]))
    assert details[0].startswith("duplicate") and details[1] == "resumed", details
    assert q1("SELECT attempt_count FROM outbox WHERE event_id=%s", d["event_id"]) == 2
    wait_status(c["workflow_id"], "waiting_for_human")
    assert node_count(c["workflow_id"], "create_work_order") == 1
    assert effects("work_order")[0]["attempts"] == 1
