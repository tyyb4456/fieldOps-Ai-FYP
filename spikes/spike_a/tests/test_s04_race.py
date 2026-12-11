"""Scenario 4 — Two workers resume the same workflow at once: one runs, the other exits safely."""

import threading
import time

import pytest

from spike import dispatcher, executor, faults
from spike import usecases as uc
from spike.locks import LockBusy
from tests.conftest import node_count, q, q1, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait, wait_assignment_review

N = 6


def _prepare():
    c = uc.create_complaint()
    executor.handle_event(q1("SELECT payload FROM outbox WHERE event_id=%s", c["event_id"]))
    d = uc.decide_review(c["review_id"], "approved", expected_version=1)
    return c, q1("SELECT payload FROM outbox WHERE event_id=%s", d["event_id"])


def _race(env, lock_kind, retry_busy):
    # Every thread sleeps inside the critical section, so the windows really overlap.
    faults.arm("executor_before_invoke", "sleep", 1.0, times=N)
    barrier = threading.Barrier(N)
    out: list[str] = []

    def go():
        barrier.wait()
        while True:
            try:
                out.append(executor.handle_event(env, lock_kind=lock_kind))
                return
            except LockBusy:
                if not retry_busy:
                    out.append("busy")
                    return
                time.sleep(0.2)  # what the Celery task's retry does

    ts = [threading.Thread(target=go) for _ in range(N)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


@pytest.mark.parametrize("lock_kind", ["lease", "advisory"])
def test_same_event_raced_in_threads(lock_kind):
    c, env = _prepare()
    out = _race(env, lock_kind, retry_busy=True)
    assert out.count("resumed") == 1, out
    assert all(o == "resumed" or o.startswith("duplicate") for o in out), out
    assert node_count(c["workflow_id"], "load_decision") == 1
    assert node_count(c["workflow_id"], "create_work_order") == 1
    assert effects("work_order")[0]["attempts"] == 1


def test_control_without_lock_runs_twice():
    """Shows why the lock is needed: LangGraph itself does not stop two concurrent resumes."""
    c, env = _prepare()
    out = _race(env, "none", retry_busy=False)
    resumed = out.count("resumed")
    runs = node_count(c["workflow_id"], "create_work_order")
    print(f"no lock: {resumed} resumed, create_work_order ran {runs}x, effects={effects('work_order')}")
    assert resumed > 1 and runs > 1  # the hazard is real
    assert len(q("SELECT * FROM work_orders")) == 1  # only the idempotent use case saved us


@pytest.mark.parametrize("lock_kind", ["lease", "advisory"])
def test_two_worker_processes(procs, lock_kind):
    env = {"SPIKE_LOCK": lock_kind}
    procs.worker(env)
    procs.worker(env)
    procs.dispatcher(env)
    c = start_and_wait()
    faults.arm("executor_before_invoke", "sleep", 1.5, times=2)
    d = decide(c["complaint_id"], "approved")
    dispatcher.publish(q1("SELECT payload FROM outbox WHERE event_id=%s", d["event_id"]))
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")
    wait_until(
        lambda: q1("SELECT count(*) FROM task_runs WHERE event_id=%s AND status='done'", d["event_id"]) == 2,
        40,
        "both copies handled",
    )
    details = [r["detail"] for r in q("SELECT detail FROM task_runs WHERE event_id=%s", d["event_id"])]
    print(lock_kind, details)
    assert sum(x == "resumed" for x in details) == 1
    assert node_count(c["workflow_id"], "create_work_order") == 1
