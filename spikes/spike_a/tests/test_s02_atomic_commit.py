"""Scenario 2 — Atomic commit: decision and outbox row commit together or not at all."""

import threading

import pytest

from spike import usecases as uc
from tests.conftest import q1


def _counts():
    return (
        q1("SELECT count(*) FROM decisions"),
        q1("SELECT count(*) FROM outbox WHERE event_type='ReviewDecided'"),
    )


def test_failed_decision_transaction_leaves_no_outbox_row():
    c = uc.create_complaint()
    with pytest.raises(RuntimeError):
        uc.decide_review(c["review_id"], "approved", expected_version=1, fail_before_commit=True)
    assert _counts() == (0, 0)
    assert q1("SELECT status FROM review_requests WHERE id=%s", c["review_id"]) == "open"


def test_committed_decision_has_exactly_one_outbox_row():
    c = uc.create_complaint()
    uc.decide_review(c["review_id"], "approved", expected_version=1)
    assert _counts() == (1, 1)
    # A second submit cannot add a second decision or a second event.
    with pytest.raises(uc.StaleDecision):
        uc.decide_review(c["review_id"], "rejected", expected_version=1)
    assert _counts() == (1, 1)


def test_concurrent_submits_one_wins():
    c = uc.create_complaint()
    barrier = threading.Barrier(8)
    results: list[str] = []

    def submit(i: int) -> None:
        barrier.wait()
        try:
            uc.decide_review(c["review_id"], "approved" if i % 2 else "rejected", expected_version=1)
            results.append("ok")
        except uc.StaleDecision:
            results.append("stale")

    ts = [threading.Thread(target=submit, args=(i,)) for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert results.count("ok") == 1
    assert _counts() == (1, 1)


def test_create_complaint_is_atomic_too():
    uc.create_complaint()
    assert q1("SELECT count(*) FROM outbox WHERE event_type='ComplaintCreated'") == 1
    assert q1("SELECT count(*) FROM review_requests") == 1
