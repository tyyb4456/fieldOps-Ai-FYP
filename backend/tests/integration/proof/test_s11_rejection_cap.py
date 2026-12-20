"""Scenario 11: three rejected assignments, with every worker replaced before each one. The
count comes from the database, so the fourth review asks for a manual selection (ADR 0011,
decisions 51 and 52)."""

import pytest

from app.application.reviews.assignment_decisions import RejectAssignment
from tests.integration.proof.conftest import Proof

pytestmark = pytest.mark.proof


def test_after_three_rejections_with_restarts_the_selection_is_manual(
    proof: Proof, pool: str
) -> None:
    proof.dispatcher()
    proof.worker(pool)
    complaint_id = proof.created()
    proof.approve(complaint_id)
    proof.waits_for_assignment(complaint_id)

    for attempt in (1, 2, 3):
        proof.kill_all()
        proof.dispatcher()
        proof.worker(pool)
        reviews = proof.assignment_reviews(complaint_id)
        assert len(reviews) == attempt
        assert not reviews[-1].manual_selection
        proof.work.decide(RejectAssignment, complaint_id, f"Not this one ({attempt}).")
        proof.wait_until(
            lambda: len(proof.assignment_reviews(complaint_id)) == attempt + 1,  # noqa: B023
            f"review {attempt + 1}",
        )
        proof.waits_for_assignment(complaint_id)

    last = proof.assignment_reviews(complaint_id)[-1]
    assert last.manual_selection
    assert len(proof.assignment_reviews(complaint_id)) == 4
