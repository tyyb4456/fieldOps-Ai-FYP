"""Scenario 8 — The interrupted node runs again on resume; it reads the DB, not the payload.

In-process (no Celery) so the graph can be driven with forged resume payloads.
"""

from langgraph.types import Command

from spike import executor
from spike import usecases as uc
from tests.conftest import node_count, q1


def _start():
    c = uc.create_complaint()
    env = q1("SELECT payload FROM outbox WHERE event_id=%s", c["event_id"])
    assert executor.handle_event(env) == "started"
    cfg = {"configurable": {"thread_id": str(c["workflow_id"])}}
    return c, cfg


def test_interrupted_node_reruns_and_work_before_it_is_idempotent():
    c, _ = _start()
    wf = c["workflow_id"]
    assert node_count(wf, "await_decision") == 1
    d = uc.decide_review(c["review_id"], "approved", expected_version=1)
    env = q1("SELECT payload FROM outbox WHERE event_id=%s", d["event_id"])
    assert executor.handle_event(env) == "resumed"
    # The node that called interrupt() ran a second time on resume.
    assert node_count(wf, "await_decision") == 2
    # Earlier nodes did not re-run, and the review request was not duplicated.
    assert node_count(wf, "verify_review") == 1
    assert q1("SELECT count(*) FROM review_requests WHERE kind='complaint'") == 1
    # The (fake) model was called once and its summary saved once.
    assert node_count(wf, "llm_call") == 1
    assert q1("SELECT summary FROM review_requests WHERE kind='complaint'")


def test_verify_review_rerun_does_not_call_model_again():
    """If verify_review itself re-runs (e.g. crash after it, before its checkpoint), no 2nd model call."""
    c, _cfg = _start()
    from spike import graph as g

    g.verify_review(
        {"workflow_id": str(c["workflow_id"]), "complaint_id": str(c["complaint_id"]), "review_version": 1}
    )
    assert node_count(c["workflow_id"], "verify_review") == 2
    assert node_count(c["workflow_id"], "llm_call") == 1


def test_forged_payload_without_decision_does_nothing():
    _c, cfg = _start()
    g = executor.graph()
    g.invoke(Command(resume={"decision": "approved"}), cfg, durability="sync")
    snap = g.get_state(cfg)
    assert [i.value["waiting_for"] for i in snap.interrupts] == ["decision"]  # waiting again
    assert q1("SELECT count(*) FROM work_orders") == 0


def test_forged_payload_cannot_override_database_decision():
    c, cfg = _start()
    uc.decide_review(c["review_id"], "rejected", expected_version=1)
    executor.graph().invoke(
        Command(resume={"decision": "approved", "review_request_id": "x"}), cfg, durability="sync"
    )
    assert q1("SELECT count(*) FROM work_orders") == 0
    assert q1("SELECT status FROM complaints WHERE id=%s", c["complaint_id"]) == "rejected"
    assert node_count(c["workflow_id"], "notify_outcome") == 1
