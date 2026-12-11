"""Scenario 9 — A decision for an old review version is rejected; a stale wake event is ignored."""

import uuid

import pytest
from psycopg.types.json import Jsonb

from spike import executor
from spike import usecases as uc
from tests.conftest import node_count, q1


def _run(event_id):
    return executor.handle_event(q1("SELECT payload FROM outbox WHERE event_id=%s", event_id))


def _to_v2():
    c = uc.create_complaint()
    _run(c["event_id"])
    d = uc.decide_review(c["review_id"], "changes_requested", expected_version=1, reason="photo?")
    _run(d["event_id"])
    e = uc.answer_information_request(d["info_request_id"], "here is a photo")
    _run(e)
    v2 = q1("SELECT id FROM review_requests WHERE complaint_id=%s AND version=2", c["complaint_id"])
    assert v2 is not None
    return c, v2


def test_decision_on_old_version_is_rejected():
    c, v2 = _to_v2()
    with pytest.raises(uc.StaleDecision):
        uc.decide_review(c["review_id"], "approved", expected_version=1)
    # UI opened v1 but v2 is current: version check fails too.
    with pytest.raises(uc.StaleDecision):
        uc.decide_review(v2, "approved", expected_version=1)
    assert q1("SELECT count(*) FROM decisions") == 1  # only the changes_requested on v1


def test_stale_wake_event_is_ignored():
    c, v2 = _to_v2()
    # A late/replayed event pointing at the v1 review arrives while the graph waits on v2.
    eid = uuid.uuid4()
    q1(
        "INSERT INTO outbox (event_id, event_type, aggregate_id, payload) VALUES (%s,'ReviewDecided',%s,%s) "
        "RETURNING 1",
        eid,
        c["workflow_id"],
        Jsonb(
            {
                "schema_version": 1,
                "event_id": str(eid),
                "workflow_id": str(c["workflow_id"]),
                "wake_key": f"review:{c['review_id']}",
            }
        ),
    )
    before = node_count(c["workflow_id"], "load_decision")
    assert _run(eid) == "ignored_stale"
    assert node_count(c["workflow_id"], "load_decision") == before
    snap = executor.graph().get_state({"configurable": {"thread_id": str(c["workflow_id"])}})
    assert [i.value["wake_key"] for i in snap.interrupts] == [f"review:{v2}"]
