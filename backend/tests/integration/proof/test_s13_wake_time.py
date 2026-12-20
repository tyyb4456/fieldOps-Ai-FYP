"""Scenario 13: how long a decision takes to wake its run (information; a loose limit only).

From the commit of the decision to the workflow's receipt of its event, through the outbox, the
dispatcher, Redis, and a worker. The receipt is written after the run has moved on, so this
includes the steps up to the next wait.
"""

import statistics

import pytest
from sqlalchemy import select

from app.infrastructure.database.models import EventReceipt, OutboxEvent
from app.workflows.ports import RECEIPT_CONSUMER
from tests.integration.proof.conftest import Proof

pytestmark = pytest.mark.proof

COMPLAINTS = 8


def test_a_decision_wakes_its_run_quickly(proof: Proof) -> None:
    proof.dispatcher()
    proof.worker()
    seconds: list[float] = []
    for _ in range(COMPLAINTS):
        complaint_id = proof.created()
        approved = proof.approve(complaint_id)
        proof.waits_for_assignment(complaint_id)
        with proof.factory() as session:
            committed = session.scalar(
                select(OutboxEvent.created_at).where(OutboxEvent.id == approved)
            )
            received = session.scalar(
                select(EventReceipt.created_at).where(
                    EventReceipt.event_id == approved, EventReceipt.consumer == RECEIPT_CONSUMER
                )
            )
        assert committed is not None and received is not None
        seconds.append((received - committed).total_seconds())

    seconds.sort()
    p95 = seconds[max(0, round(0.95 * len(seconds)) - 1)]
    print(
        f"wake time over {len(seconds)} decisions: p50 {statistics.median(seconds):.3f} s,"
        f" p95 {p95:.3f} s, max {seconds[-1]:.3f} s"
    )
    assert p95 < 5
