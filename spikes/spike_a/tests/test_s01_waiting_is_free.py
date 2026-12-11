"""Scenario 1 — Waiting is free; survives a restart of every process."""

from tests.conftest import broker_backlog, q1, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait, wait_assignment_review


def test_happy_path_smoke(stack):
    c = start_and_wait()
    decide(c["complaint_id"], "approved")
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")
    decide(c["complaint_id"], "approved", kind="assignment")
    wait_status(c["workflow_id"], "completed")
    assert len(effects("work_order")) == 1


def test_waiting_holds_no_worker_and_survives_full_restart(procs):
    procs.dispatcher()
    procs.worker()
    c = start_and_wait()

    # While waiting: no task running, nothing queued, nothing unacked.
    wait_until(lambda: q1("SELECT count(*) FROM task_runs WHERE status='running'") == 0, 10)
    assert broker_backlog() == {"queued": 0, "unacked": 0}
    assert q1("SELECT count(*) FROM outbox WHERE status='pending'") == 0

    # Restart everything: workers and dispatcher are gone.
    procs.kill_all()
    assert procs.alive() == []
    d = decide(c["complaint_id"], "approved")
    assert q1("SELECT status FROM outbox WHERE event_id=%s", d["event_id"]) == "pending"

    procs.dispatcher()
    procs.worker()
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")
    assert len(effects("work_order")) == 1
    wait_until(lambda: q1("SELECT count(*) FROM task_runs WHERE status='running'") == 0, 10)
    assert broker_backlog() == {"queued": 0, "unacked": 0}
