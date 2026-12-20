"""Scenario 12: the checkpoint database is away, when the event arrives or in the middle of the
run. The task fails as transient, is tried again, and goes on from the last good checkpoint;
nothing pretends to have progressed, and the work order is made once."""

import time
from collections.abc import Iterator
from typing import Any

import pytest
from psycopg_pool import PoolTimeout
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.application.reviews.complaint_decisions import ApproveComplaint
from app.infrastructure.database.models import WorkOrder
from app.workers.workflow import WorkflowEnvelope
from app.workflows.executor import Outcome
from tests.integration.proof.conftest import Proof, S
from tests.integration.proof.faults import PAUSE_SECONDS
from tests.integration.proof.proxy import TcpProxy

pytestmark = pytest.mark.proof


@pytest.fixture
def proxy(proof: Proof) -> Iterator[TcpProxy]:
    url = make_url(proof.settings.database_url.get_secret_value())
    made = TcpProxy(url.host or "localhost", url.port or 5432)
    yield made
    made.close()


def _through(proof: Proof, proxy: TcpProxy) -> str:
    url = make_url(proof.settings.database_url.get_secret_value())
    return url.set(host="127.0.0.1", port=proxy.port).render_as_string(hide_password=False)


def test_the_checkpoints_are_away_when_the_event_arrives(proof: Proof, proxy: TcpProxy) -> None:
    proof.dispatcher()
    proof.worker(PROOF_CHECKPOINT_URL=_through(proof, proxy), PROOF_VISIBILITY_TIMEOUT="120")
    complaint_id = proof.created()

    proxy.cut()
    approved = proof.approve(complaint_id)
    # Long enough for a try that waits for a connection (5 s) and fails.
    time.sleep(8)
    run = proof.run(complaint_id)
    assert run is not None and run.current_stage == "complaint_review"
    assert proof.receipts(approved) == 0

    proxy.restore()
    proof.waits_for_assignment(complaint_id, timeout=120)
    assert proof.receipts(approved) == 1
    assert proof.work_orders(complaint_id) == 1


def test_the_checkpoints_go_away_in_the_middle_of_the_run(proof: Proof, proxy: TcpProxy) -> None:
    proof.dispatcher()
    proof.worker(
        PROOF_CHECKPOINT_URL=_through(proof, proxy),
        PROOF_VISIBILITY_TIMEOUT="120",
        PROOF_FAULT="pause_after_work_order",
    )
    complaint_id = proof.created()

    approved = proof.approve(complaint_id)
    # The node has made the work order and waits; its checkpoint is not written yet.
    proof.wait_until(lambda: proof.work_orders(complaint_id) == 1, "the work order")
    proxy.cut()
    time.sleep(PAUSE_SECONDS + 6)
    assert proof.receipts(approved) == 0
    run = proof.run(complaint_id)
    assert run is not None and run.execution_status is not S.WAITING_FOR_HUMAN

    proxy.restore()
    proof.waits_for_assignment(complaint_id, timeout=120)
    assert proof.receipts(approved) == 1
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1


@pytest.mark.parametrize("failed_put", [0, 1, 3])
def test_a_step_whose_writes_were_saved_but_not_its_checkpoint(
    proof: Proof, failed_put: int
) -> None:
    """The checkpointer saves a step's writes and goes away before the next checkpoint. The graph
    then shows no next node, as if it had ended, but it has not: the retry goes on from the
    saved writes (found on Linux, where the cut above sometimes falls just there)."""
    work = proof.work
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    work.intake.decide(ApproveComplaint, complaint_id)
    approved = proof.saved(proof.event_id(complaint_id, "ComplaintApproved"))

    saver: Any = work.runtime.checkpoints.saver()
    real_put = saver.put
    puts = {"armed": False, "seen": 0}

    @event.listens_for(proof.factory, "after_flush")
    def _arm(session: Session, _: object) -> None:
        if any(isinstance(row, WorkOrder) for row in session.new):
            puts["armed"] = True

    def put(*args: Any, **kwargs: Any) -> Any:
        if puts["armed"]:
            puts["seen"] += 1
            if puts["seen"] == failed_put + 1:
                raise PoolTimeout("the checkpoint database went away")
        return real_put(*args, **kwargs)

    saver.put = put
    try:
        with pytest.raises(PoolTimeout):
            work.runtime.run(WorkflowEnvelope.of(approved))
    finally:
        saver.put = real_put
        event.remove(proof.factory, "after_flush", _arm)

    assert work.runtime.run(WorkflowEnvelope.of(approved)) is Outcome.RECOVERED
    run = proof.waits_for_assignment(complaint_id, timeout=1)
    assert run.execution_status is S.WAITING_FOR_HUMAN
    assert proof.receipts(approved.id) == 1
    assert proof.work_orders(complaint_id) == 1
    assert len(proof.assignment_reviews(complaint_id)) == 1
