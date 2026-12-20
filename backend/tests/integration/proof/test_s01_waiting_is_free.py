"""Scenario 1: a run that waits holds no worker, no message, and no lease, and it wakes from an
outbox event even after every process was replaced."""

import pytest

from tests.integration.proof.conftest import Proof, S

pytestmark = pytest.mark.proof


def test_waiting_holds_nothing_and_survives_a_restart_of_everything(
    proof: Proof, pool: str
) -> None:
    proof.dispatcher()
    proof.worker(pool)
    complaint_id = proof.created()
    run = proof.run(complaint_id)
    assert run is not None

    # Nothing runs and nothing is held while the run waits for a person.
    proof.wait_until(lambda: proof.backlog() == (0, 0), "the queue is empty")
    assert proof.lease_owner(run.id) is None

    proof.kill_all()
    # The admin decides while no process runs.
    approved = proof.approve(complaint_id)
    proof.dispatcher()
    proof.worker(pool)

    proof.waits_for_assignment(complaint_id)
    assert proof.receipts(approved) == 1
    assert proof.work_orders(complaint_id) == 1
    run = proof.run(complaint_id)
    assert run is not None and run.execution_status is S.WAITING_FOR_HUMAN
