"""Scenario 7: the dispatcher dies after it gave the event to Redis, before it marked it as sent.
The next dispatcher sends it again, and the worker sees a duplicate."""

import pytest
from sqlalchemy import update

from app.common.types import OutboxStatus
from app.infrastructure.database.models import OutboxEvent
from tests.integration.proof.conftest import Proof
from tests.integration.proof.faults import DISPATCHER_EXIT_CODE

pytestmark = pytest.mark.proof


def test_an_event_sent_twice_after_a_crash_has_one_effect(proof: Proof, pool: str) -> None:
    first = proof.dispatcher(PROOF_FAULT="exit_after_publish:ComplaintApproved")
    proof.worker(pool)
    complaint_id = proof.created()

    approved = proof.approve(complaint_id)
    first.wait(timeout=60)
    assert first.returncode == DISPATCHER_EXIT_CODE
    row = proof.outbox(approved)
    assert row.status is OutboxStatus.PENDING
    assert row.claimed_by is not None
    # The worker got it anyway.
    proof.waits_for_assignment(complaint_id)

    # The claim lasts a minute; as if it had run out.
    with proof.factory.begin() as session:
        session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == approved)
            .values(claimed_until=OutboxEvent.created_at)
        )
    proof.dispatcher()
    proof.wait_until(lambda: proof.outbox(approved).status is OutboxStatus.DISPATCHED, "sent again")
    proof.wait_until(lambda: proof.backlog() == (0, 0), "the copy was handled")

    assert proof.receipts(approved) == 1
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1
    assert proof.outbox(approved).attempt_count == 2
