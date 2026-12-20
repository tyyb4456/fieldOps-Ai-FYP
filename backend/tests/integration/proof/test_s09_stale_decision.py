"""Scenario 9: a decision on an old version of the review is refused, and an old wake event does
not move a run that waits for a newer one."""

from uuid import uuid4

import pytest

from app.application.reviews.complaint_decisions import ApproveComplaint, RequestComplaintChanges
from app.application.reviews.decisions import DecisionInput
from app.common.exceptions import AppError
from app.workflows.executor import EventKind, Outcome, WorkflowEvent
from app.workflows.lifecycle import review_key
from tests.integration.proof.conftest import Proof, S

pytestmark = pytest.mark.proof


def test_an_old_decision_and_an_old_event_change_nothing(proof: Proof) -> None:
    work = proof.work
    intake = work.intake
    complaint_id = intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    first = intake.review(complaint_id)
    intake.decide(RequestComplaintChanges, complaint_id, "Which room?")
    work.play()
    intake.answer(work.question(complaint_id).id)
    work.play()
    second = intake.review(complaint_id)
    assert second.version == first.version + 1
    run = proof.waits(complaint_id, S.WAITING_FOR_HUMAN, review_key(second.id))

    # A decision for the first version, as from a stale screen.
    with pytest.raises(AppError):
        ApproveComplaint(intake.uow).execute(
            intake.admin,
            DecisionInput(review_id=first.id, expected_version=first.version, comment="Yes."),
            idempotency_key=f"stale-{uuid4()}",
        )

    # The wake event of the first version, delivered again.
    replay = WorkflowEvent(
        event_id=uuid4(),
        organization_id=proof.world.organization_id,
        run_id=run.id,
        kind=EventKind.WAKE,
        wake_key=review_key(first.id),
    )
    assert work.runtime.executor.handle(replay) is Outcome.IGNORED_STALE
    proof.waits(complaint_id, S.WAITING_FOR_HUMAN, review_key(second.id))
    assert proof.work_orders(complaint_id) == 0

    intake.decide(ApproveComplaint, complaint_id)
    work.play()
    assert proof.work_orders(complaint_id) == 1
