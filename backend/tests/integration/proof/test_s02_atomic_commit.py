"""Scenario 2: a decision and its event are committed together, or neither is; and of many
decisions at once, one wins."""

from typing import Any

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.reviews.complaint_decisions import ApproveComplaint
from app.application.reviews.decisions import DecisionInput
from app.common.exceptions import AppError
from app.domain.approvals.enums import ApprovalStatus
from app.infrastructure.database.engine import build_session_factory
from app.infrastructure.database.models import OutboxEvent
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from tests.integration.proof.conftest import Proof
from tests.integration.test_intake import key, together

pytestmark = pytest.mark.proof


def _approvals(proof: Proof, complaint_id: Any) -> int:
    with proof.factory() as session:
        return (
            session.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(
                    OutboxEvent.event_type == "ComplaintApproved",
                    OutboxEvent.payload["complaint_id"].astext == str(complaint_id),
                )
            )
            or 0
        )


def test_a_failed_commit_leaves_neither_the_decision_nor_its_event(proof: Proof) -> None:
    intake = proof.work.intake
    complaint_id = intake.create(confirm_not_duplicate=True).complaint_id
    breaking: sessionmaker[Session] = build_session_factory(proof.factory.kw["bind"])

    @event.listens_for(breaking, "before_commit")
    def _fail(_: Session) -> None:
        raise RuntimeError("the database went away at the commit")

    review = intake.review(complaint_id)
    with pytest.raises(RuntimeError):
        ApproveComplaint(unit_of_work_factory(breaking)).execute(
            intake.admin,
            DecisionInput(review_id=review.id, expected_version=review.version, comment="Yes."),
            idempotency_key=key(),
        )

    assert intake.review(complaint_id).status == ApprovalStatus.PENDING
    assert _approvals(proof, complaint_id) == 0

    intake.decide(ApproveComplaint, complaint_id)
    assert intake.review(complaint_id).status == ApprovalStatus.APPROVED
    assert _approvals(proof, complaint_id) == 1


def test_of_eight_decisions_at_once_one_wins(proof: Proof) -> None:
    intake = proof.work.intake
    complaint_id = intake.create(confirm_not_duplicate=True).complaint_id

    results = together(*[lambda: intake.decide(ApproveComplaint, complaint_id)] * 8)

    assert sum(not isinstance(result, AppError) for result in results) == 1
    assert _approvals(proof, complaint_id) == 1
