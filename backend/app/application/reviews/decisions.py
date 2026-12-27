"""What all answers of an admin to a review have in common (Doc 03 §4.7, Doc 09 §11).

Each answer is its own use case with its own permission. All of them lock the complaint first
and then the review, so of two admins who answer at the same time exactly one succeeds.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.lifecycle import move_review
from app.application.permissions import Permission
from app.application.ports import EventPayload, StoredResult, UnitOfWork, UnitOfWorkFactory
from app.application.reviews.ports import DecisionRecord, ReviewRecord
from app.application.workflow_runs.runs import current_run_number
from app.common.exceptions import InvalidInputError, NotFoundError, StaleVersionError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.work_orders.customer_report import ReportChoices

MAX_COMMENT = 2000


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionInput:
    review_id: UUID
    # The version of the review that the admin saw.
    expected_version: int
    comment: str | None = None
    # Only to accept a report: what the customer reads of it.
    customer_report: ReportChoices | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionResult:
    review_id: UUID
    decision_id: UUID
    outcome: DecisionOutcome
    complaint_id: UUID
    complaint_status: ComplaintStatus
    recorded_at: datetime


def clean_comment(value: str | None, *, required: bool) -> str | None:
    cleaned = (value or "").strip() or None
    if cleaned is None and required:
        raise InvalidInputError("A comment is required.", details={"field": "comment"})
    if cleaned is not None and len(cleaned) > MAX_COMMENT:
        raise InvalidInputError("The comment is too long.", details={"field": "comment"})
    return cleaned


@dataclass(frozen=True, slots=True)
class OpenReview:
    """The locked rows that a decision is about, and the decision itself."""

    complaint: ComplaintRecord
    review: ReviewRecord
    # What the admin sent.
    decision: DecisionInput


class ReviewDecision:
    """What every answer does. A subclass adds what happens to the complaint."""

    _approval_type: ClassVar[ApprovalType]
    required_permission: ClassVar[Permission]
    _outcome: ClassVar[DecisionOutcome]
    _operation: ClassVar[Operation]
    _action: ClassVar[str]
    _comment_required: ClassVar[bool] = False
    _has_customer_report: ClassVar[bool] = False

    @classmethod
    def comment_required(cls) -> bool:
        return cls._comment_required

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _begin(
        self,
        uow: UnitOfWork,
        decision: DecisionInput,
        comment: str | None,
        key: str,
        more: Mapping[str, object] | None = None,
    ) -> StoredResult | None:
        return uow.idempotency.begin(
            # One name for all answers: the same key with another answer is a mistake.
            operation="review.decide",
            key=key,
            request={
                "review_id": decision.review_id,
                "expected_version": decision.expected_version,
                "outcome": self._outcome,
                "comment": comment,
                **(more or {}),
            },
        )

    def _open(self, uow: UnitOfWork, decision: DecisionInput) -> OpenReview:
        if decision.customer_report is not None and not self._has_customer_report:
            raise InvalidInputError(
                "Only an accepted report has something for the customer.",
                details={"field": "customer_report"},
            )
        found = uow.reviews.get(decision.review_id)
        if found.approval_type is not self._approval_type:
            raise NotFoundError()
        complaint = uow.lifecycle.get(found.complaint_id, lock=True)
        review = uow.reviews.get(decision.review_id, lock=True)
        if review.version != decision.expected_version:
            raise StaleVersionError(details={"current_version": review.version})
        return OpenReview(complaint, review, decision)

    def _decide(
        self,
        uow: UnitOfWork,
        open_: OpenReview,
        comment: str | None,
        conditions: Collection[Condition] = (),
    ) -> DecisionRecord:
        move_review(
            uow,
            open_.review,
            ApprovalStatus(self._outcome),
            operation=self._operation,
            party=Party.ADMIN,
            conditions=conditions,
        )
        return uow.reviews.add_decision(open_.review.id, self._outcome, reason=comment)

    def _record(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        open_: OpenReview,
        moved: ComplaintRecord,
        decision: DecisionRecord,
        *,
        event_type: str,
        payload: EventPayload | None = None,
        changes: Mapping[str, object] | None = None,
    ) -> DecisionResult:
        """The audit and the outbox event, in the transaction of the decision."""
        uow.audit.record(
            action=self._action,
            resource_type="complaint",
            resource_id=moved.id,
            reason=decision.reason,
            changes={
                "review_id": open_.review.id,
                "review_kind": open_.review.kind,
                "status": {"old": open_.complaint.status, "new": moved.status},
                # Allowed, but it must be easy to find (ADR 0006, decision 27).
                "own_complaint": open_.complaint.customer_account_id in actor.account_ids
                or open_.complaint.created_by_user_id == actor.user_id,
                **(changes or {}),
            },
        )
        uow.outbox.add(
            event_type=event_type,
            aggregate_type="complaint",
            aggregate_id=moved.id,
            payload={
                "complaint_id": str(moved.id),
                "review_id": str(open_.review.id),
                "review_kind": open_.review.kind,
                "work_order_id": None
                if open_.review.work_order_id is None
                else str(open_.review.work_order_id),
                "run_number": current_run_number(moved),
                **(payload or {}),
            },
        )
        return DecisionResult(
            review_id=open_.review.id,
            decision_id=decision.id,
            outcome=self._outcome,
            complaint_id=moved.id,
            complaint_status=moved.status,
            recorded_at=decision.decided_at,
        )

    @staticmethod
    def _complete(uow: UnitOfWork, key: str, result: DecisionResult) -> None:
        uow.idempotency.complete(
            operation="review.decide",
            key=key,
            resource_id=result.decision_id,
            result={
                "complaint_id": result.complaint_id,
                "complaint_status": result.complaint_status,
                "recorded_at": result.recorded_at.isoformat(),
            },
        )

    def _replay(self, decision: DecisionInput, stored: StoredResult) -> DecisionResult:
        assert stored.resource_id is not None  # noqa: S101 - _complete always stores it
        return DecisionResult(
            review_id=decision.review_id,
            decision_id=stored.resource_id,
            outcome=self._outcome,
            complaint_id=UUID(str(stored.result["complaint_id"])),
            complaint_status=ComplaintStatus(str(stored.result["complaint_status"])),
            recorded_at=datetime.fromisoformat(str(stored.result["recorded_at"])),
        )


class OrdinaryDecision(ReviewDecision):
    """Every decision that needs nothing but a comment: all but the choice of a technician. So the
    review screen and a card in the admin's chat (ADR 0012) run the same code, with the same
    checks, audit and outbox event."""

    def execute(
        self, actor: ActorContext, decision: DecisionInput, *, idempotency_key: str
    ) -> DecisionResult:
        """From the review screen."""
        actor.require(self.required_permission)
        comment = clean_comment(decision.comment, required=self._comment_required)
        with self._open_unit_of_work(actor) as uow:
            choices = decision.customer_report
            more = None if choices is None else {"customer_report": choices.facts()}
            stored = self._begin(uow, decision, comment, idempotency_key, more)
            if stored is not None:
                return self._replay(decision, stored)
            result = self.decide_in(uow, actor, decision)
            self._complete(uow, idempotency_key, result)
            uow.commit()
            return result

    def decide_in(
        self, uow: UnitOfWork, actor: ActorContext, decision: DecisionInput
    ) -> DecisionResult:
        """In the caller's transaction, which commits. The click on a card calls this."""
        actor.require(self.required_permission)
        comment = clean_comment(decision.comment, required=self._comment_required)
        return self._apply(uow, actor, self._open(uow, decision), comment)

    def _apply(
        self, uow: UnitOfWork, actor: ActorContext, open_: OpenReview, comment: str | None
    ) -> DecisionResult:
        raise NotImplementedError
