"""Extra (found during the spike) — A decision committed before the graph reaches its interrupt.

CreateComplaint creates review v1 in its own transaction, so an admin can decide before the
ComplaintCreated event is processed. The ReviewDecided event then finds no matching interrupt
and is ignored. Without a pre-interrupt check in the await node the workflow would wait forever.

Driven in-process so the worst delivery order is deterministic.
"""

from spike import executor
from spike import usecases as uc
from tests.conftest import q1, receipts_for
from tests.flows import effects


def _run(event_id):
    return executor.handle_event(q1("SELECT payload FROM outbox WHERE event_id=%s", event_id))


def test_decision_event_before_start_event():
    c = uc.create_complaint()
    d = uc.decide_review(c["review_id"], "approved", expected_version=1)
    assert _run(d["event_id"]) == "ignored_not_started"  # arrives first, nothing to wake
    assert _run(c["event_id"]) == "started"  # start run finds the decision and keeps going
    assert receipts_for(c["workflow_id"]) == ["ignored_not_started", "started"]
    assert len(effects("work_order")) == 1
    assert q1("SELECT count(*) FROM review_requests WHERE kind='assignment'") == 1
