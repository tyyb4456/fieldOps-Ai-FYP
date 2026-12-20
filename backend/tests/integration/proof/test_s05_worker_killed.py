"""Scenario 5: a worker dies right after the work order was committed, before the checkpoint.
The run goes on from its last checkpoint, and the work order is not made twice.

Two ways back: Redis gives the dead worker's message to another worker (``acks_late``; at
once with the prefork pool, after the visibility timeout with the solo pool), or the reconciler
finds the stalled run (Doc 08 §15). On Windows an idle worker never gives messages back, so
there only the reconciler path is tested.
"""

import pytest

from app.application.workflow_runs.ports import RECOVER_EVENT
from app.infrastructure.execution.recovery import reconcile_workflows
from tests.integration.proof.conftest import WINDOWS, Proof, S
from tests.integration.proof.faults import WORKER_EXIT_CODE

pytestmark = pytest.mark.proof

DIE = {"PROOF_FAULT": "exit_after_work_order"}


@pytest.mark.skipif(WINDOWS, reason="idle workers on Windows never give messages back")
def test_redis_gives_the_message_of_a_dead_worker_to_another(proof: Proof, pool: str) -> None:
    proof.dispatcher()
    first = proof.worker(pool, **DIE)
    complaint_id = proof.created()

    approved = proof.approve(complaint_id)
    if pool == "solo":
        # The whole worker dies; a new one takes the message after the visibility timeout.
        first.wait(timeout=60)
        assert first.returncode != 0
        assert proof.work_orders(complaint_id) == 1
        proof.worker(pool)
    # With prefork only the child dies, and its parent gives the message back at once.

    run = proof.waits_for_assignment(complaint_id, timeout=90)
    assert proof.receipts(approved) == 1
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1
    assert run.execution_status is S.WAITING_FOR_HUMAN


def test_the_reconciler_sends_the_run_of_a_dead_worker_on(proof: Proof) -> None:
    proof.dispatcher()
    # Redis would give the message back only after an hour.
    first = proof.worker("solo", PROOF_VISIBILITY_TIMEOUT="3600", **DIE)
    complaint_id = proof.created()

    proof.approve(complaint_id)
    first.wait(timeout=60)
    assert first.returncode == WORKER_EXIT_CODE
    assert proof.work_orders(complaint_id) == 1
    run = proof.run(complaint_id)
    assert run is not None and run.execution_status is S.RUNNING
    proof.worker("solo", PROOF_VISIBILITY_TIMEOUT="3600")

    # Five minutes later, and the lease ran out.
    proof.age(run.id)
    assert reconcile_workflows(proof.factory, stall_seconds=300, recover_limit=3) >= 1
    recover = proof.event_id(complaint_id, RECOVER_EVENT)

    run = proof.waits_for_assignment(complaint_id, timeout=90)
    assert proof.receipts(recover) == 1
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1
    assert run.recover_count == 0
