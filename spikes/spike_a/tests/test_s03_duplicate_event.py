"""Scenario 3 — The same event delivered twice causes one effect."""

import time

from spike import dispatcher
from tests.conftest import node_count, q, q1, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait, wait_assignment_review


def _outcomes(event_id):
    return [
        r["detail"] for r in q("SELECT detail FROM task_runs WHERE event_id=%s AND status='done'", event_id)
    ]


def test_same_message_published_twice(procs):
    procs.worker()
    procs.worker()  # two consumers, so the copies may run in parallel
    procs.dispatcher()
    c = start_and_wait()
    d = decide(c["complaint_id"], "approved")
    payload = q1("SELECT payload FROM outbox WHERE event_id=%s", d["event_id"])
    dispatcher.publish(payload)  # extra copy, before or alongside the dispatcher's own
    dispatcher.publish(payload)  # and another
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")
    wait_until(lambda: len(_outcomes(d["event_id"])) == 3, 30, "all 3 copies handled")

    outcomes = _outcomes(d["event_id"])
    assert sum(o == "resumed" for o in outcomes) == 1, outcomes
    assert node_count(c["workflow_id"], "load_decision") == 1
    assert node_count(c["workflow_id"], "create_work_order") == 1
    [wo] = effects("work_order")
    assert wo["attempts"] == 1


def test_outbox_row_redispatched_after_completion(stack):
    c = start_and_wait()
    d = decide(c["complaint_id"], "approved")
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")
    # Operator (or a bug) resets the row: dispatcher sends it again much later.
    q1("UPDATE outbox SET status='pending', claimed_until=NULL WHERE event_id=%s RETURNING 1", d["event_id"])
    wait_until(lambda: len(_outcomes(d["event_id"])) == 2, 30)
    time.sleep(0.5)
    assert _outcomes(d["event_id"])[1].startswith("duplicate")
    assert node_count(c["workflow_id"], "load_decision") == 1
    assert effects("work_order")[0]["attempts"] == 1
