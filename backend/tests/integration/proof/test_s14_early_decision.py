"""Scenario 14 (found in Spike A): the decision arrives before the run waits for it. The node
looks in the database before it waits, so the run does not wait forever (ADR 0002)."""

import pytest

from app.application.reviews.complaint_decisions import ApproveComplaint
from app.workers.workflow import WorkflowEnvelope
from app.workflows.executor import Outcome
from tests.integration.proof.conftest import Proof

pytestmark = pytest.mark.proof


def test_a_decision_before_the_run_started(proof: Proof) -> None:
    work = proof.work
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    # The admin is faster than the worker: the review exists from the start.
    work.intake.decide(ApproveComplaint, complaint_id)

    # ComplaintCreated first: the run must not wait for a review that was decided.
    created = next(e for e in work.events() if e.event_type == "ComplaintCreated")
    work.handle(created)
    work.done(created)
    assert proof.work_orders(complaint_id) == 1
    # The ComplaintApproved that comes afterwards finds nothing to wake.
    approved = next(e for e in work.events() if e.event_type == "ComplaintApproved")
    assert work.runtime.run(WorkflowEnvelope.of(approved)) is Outcome.IGNORED_STALE
    work.done(approved)
    work.play()
    proof.waits_for_assignment(complaint_id, timeout=5)


def test_a_decision_before_the_run_waits_with_real_processes(proof: Proof, pool: str) -> None:
    complaint_id = proof.work.intake.create(confirm_not_duplicate=True).complaint_id
    proof.work.intake.decide(ApproveComplaint, complaint_id)
    proof.dispatcher()
    proof.worker(pool)

    proof.waits_for_assignment(complaint_id)
    assert proof.work_orders(complaint_id) == 1
