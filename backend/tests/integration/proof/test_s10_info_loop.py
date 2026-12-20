"""Scenario 10: the loop of questions to the customer. Changes asked, answered, a new version of
the review, approved; and two rounds, then a rejection."""

from uuid import UUID

import pytest

from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.domain.complaints.enums import ComplaintStatus
from app.workflows.lifecycle import info_key, review_key
from tests.integration.proof.conftest import Proof, S

pytestmark = pytest.mark.proof


def _round(proof: Proof, complaint_id: UUID) -> None:
    """The admin asks, the run waits for the customer, who answers; a new version waits."""
    work, intake = proof.work, proof.work.intake
    intake.decide(RequestComplaintChanges, complaint_id, "Which room?")
    work.play()
    question = work.question(complaint_id).id
    proof.waits(complaint_id, S.WAITING_FOR_EXTERNAL_INPUT, info_key(question))
    intake.answer(question)
    work.play()
    newest = intake.review(complaint_id)
    proof.waits(complaint_id, S.WAITING_FOR_HUMAN, review_key(newest.id))


def test_a_question_answered_and_then_approved(proof: Proof) -> None:
    work = proof.work
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    _round(proof, complaint_id)
    assert work.intake.review(complaint_id).version == 2

    work.intake.decide(ApproveComplaint, complaint_id)
    work.play()
    assert proof.work_orders(complaint_id) == 1
    proof.waits(complaint_id, S.WAITING_FOR_HUMAN, "review:")


def test_two_rounds_and_then_a_rejection(proof: Proof) -> None:
    work = proof.work
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    _round(proof, complaint_id)
    _round(proof, complaint_id)
    assert work.intake.review(complaint_id).version == 3

    work.intake.decide(RejectComplaint, complaint_id, "Not ours.")
    work.play()
    assert work.intake.row(complaint_id).status is ComplaintStatus.REJECTED
    run = proof.run(complaint_id)
    assert run is not None and run.execution_status is S.COMPLETED
    assert proof.work_orders(complaint_id) == 0
