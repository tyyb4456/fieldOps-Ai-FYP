"""Scenario 4: copies of one event at the same moment, in threads and in two worker processes;
the run is advanced once."""

import threading

import pytest

from app.common.exceptions import WorkflowBusyError
from app.workers.workflow import WorkflowEnvelope
from app.workflows.executor import Outcome
from tests.integration.proof.conftest import Proof

pytestmark = pytest.mark.proof


def test_six_threads_advance_the_run_once(proof: Proof) -> None:
    work = proof.work
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    approved = proof.approve(complaint_id)
    envelope = WorkflowEnvelope.of(proof.saved(approved))
    start = threading.Barrier(6)
    results: list[object] = []
    lock = threading.Lock()

    def one() -> None:
        start.wait()
        try:
            outcome: object = work.runtime.run(envelope)
        except WorkflowBusyError as error:
            outcome = error
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=one) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert results.count(Outcome.RESUMED) == 1
    assert all(
        result in (Outcome.RESUMED, Outcome.DUPLICATE) or isinstance(result, WorkflowBusyError)
        for result in results
    )
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1


def test_two_worker_processes_advance_the_run_once(proof: Proof, pool: str) -> None:
    proof.dispatcher()
    proof.worker(pool)
    complaint_id = proof.created()
    proof.kill_all()
    approved = proof.approve(complaint_id)
    # Six copies wait in the queue before any worker runs, so both take one at once.
    for _ in range(6):
        proof.publish(approved)
    proof.worker(pool)
    proof.worker(pool)

    proof.waits_for_assignment(complaint_id)
    proof.wait_until(lambda: proof.backlog() == (0, 0), "every copy was handled", 90)
    assert proof.receipts(approved) == 1
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1
