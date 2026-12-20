"""Scenario 3: the same event reaches two workers several times, and the dispatcher sends it
again; it has one effect and one receipt."""

import pytest
from sqlalchemy import update

from app.common.types import OutboxStatus
from app.infrastructure.database.models import OutboxEvent
from tests.integration.proof.conftest import Proof

pytestmark = pytest.mark.proof


def test_an_event_that_comes_many_times_has_one_effect(proof: Proof, pool: str) -> None:
    proof.dispatcher()
    proof.worker(pool)
    proof.worker(pool)
    complaint_id = proof.created()
    approved = proof.approve(complaint_id)
    proof.waits_for_assignment(complaint_id)

    for _ in range(3):
        proof.publish(approved)
    # And the dispatcher once more, as after a crash before it marked the event.
    with proof.factory.begin() as session:
        session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == approved)
            .values(status=OutboxStatus.PENDING, dispatched_at=None)
        )
    proof.wait_until(lambda: proof.outbox(approved).status is OutboxStatus.DISPATCHED, "sent again")
    proof.wait_until(lambda: proof.backlog() == (0, 0), "every copy was handled")

    assert proof.receipts(approved) == 1
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1
    proof.waits_for_assignment(complaint_id)
