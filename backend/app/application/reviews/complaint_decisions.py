"""An admin's answer to a complaint review (Doc 03 §4.7, Doc 09 §11).

Each answer is its own use case with its own permission. All of them lock the complaint first
and then the review, so of two admins who answer at the same time exactly one succeeds.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.information_requests.ports import NewInformationRequest
from app.application.lifecycle import move_complaint, move_review
from app.application.permissions import Permission
from app.application.ports import EventPayload, StoredResult, UnitOfWork, UnitOfWorkFactory
from app.application.reviews.ports import DecisionRecord, ReviewRecord
from app.common.exceptions import InvalidInputError, NotFoundError, StaleVersionError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
)
from app.domain.information_requests.fields import CLARIFICATION_FIELDS
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.organizations.enums import Role

MAX_COMMENT = 2000


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionInput:
    review_id: UUID
    # The version of the review that the admin saw.
    expected_version: int
    comment: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionResult:
    review_id: UUID
    decision_id: UUID
    outcome: DecisionOutcome
    complaint_id: UUID
    complaint_status: ComplaintStatus
    recorded_at: datetime


def _comment(value: str | None, *, required: bool) -> str | None:
    cleaned = (value or "").strip() or None
    if cleaned is None and required:
        raise InvalidInputError("A comment is required.", details={"field": "comment"})
    if cleaned is not None and len(cleaned) > MAX_COMMENT:
        raise InvalidInputError("The comment is too long.", details={"field": "comment"})
    return cleaned


@dataclass(frozen=True, slots=True)
class _Open:
    """The locked rows that a decision is about."""

    complaint: ComplaintRecord
    review: ReviewRecord


class _ComplaintDecision:
    required_permission: ClassVar[Permission]
    _outcome: ClassVar[DecisionOutcome]
    _operation: ClassVar[Operation]
    _action: ClassVar[str]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _begin(
        self, uow: UnitOfWork, decision: DecisionInput, comment: str | None, key: str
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
            },
        )

    def _open(self, uow: UnitOfWork, decision: DecisionInput) -> _Open:
        found = uow.reviews.get(decision.review_id)
        if found.approval_type is not ApprovalType.COMPLAINT_REVIEW:
            raise NotFoundError()
        complaint = uow.lifecycle.get(found.complaint_id, lock=True)
        review = uow.reviews.get(decision.review_id, lock=True)
        if review.version != decision.expected_version:
            raise StaleVersionError(details={"current_version": review.version})
        return _Open(complaint, review)

    def _decide(self, uow: UnitOfWork, open_: _Open, comment: str | None) -> DecisionRecord:
        move_review(
            uow,
            open_.review,
            ApprovalStatus(self._outcome),
            operation=self._operation,
            party=Party.ADMIN,
        )
        return uow.reviews.add_decision(open_.review.id, self._outcome, reason=comment)

    def _finish(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        open_: _Open,
        moved: ComplaintRecord,
        decision: DecisionRecord,
        key: str,
        *,
        event_type: str,
        payload: EventPayload | None = None,
    ) -> DecisionResult:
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
                **(payload or {}),
            },
        )
        uow.idempotency.complete(
            operation="review.decide",
            key=key,
            resource_id=decision.id,
            result={
                "complaint_id": moved.id,
                "complaint_status": moved.status,
                "recorded_at": decision.decided_at.isoformat(),
            },
        )
        uow.commit()
        return DecisionResult(
            review_id=open_.review.id,
            decision_id=decision.id,
            outcome=self._outcome,
            complaint_id=moved.id,
            complaint_status=moved.status,
            recorded_at=decision.decided_at,
        )

    def _replay(self, decision: DecisionInput, stored: StoredResult) -> DecisionResult:
        assert stored.resource_id is not None  # noqa: S101 - _finish always stores it
        return DecisionResult(
            review_id=decision.review_id,
            decision_id=stored.resource_id,
            outcome=self._outcome,
            complaint_id=UUID(str(stored.result["complaint_id"])),
            complaint_status=ComplaintStatus(str(stored.result["complaint_status"])),
            recorded_at=datetime.fromisoformat(str(stored.result["recorded_at"])),
        )


class ApproveComplaint(_ComplaintDecision):
    """The workflow creates the work order afterwards, from the outbox event."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_APPROVE
    _outcome = DecisionOutcome.APPROVED
    _operation = Operation.APPROVE_COMPLAINT
    _action = "complaint.approved"

    def execute(
        self, actor: ActorContext, decision: DecisionInput, *, idempotency_key: str
    ) -> DecisionResult:
        actor.require(self.required_permission)
        comment = _comment(decision.comment, required=False)
        with self._open_unit_of_work(actor) as uow:
            stored = self._begin(uow, decision, comment, idempotency_key)
            if stored is not None:
                return self._replay(decision, stored)
            open_ = self._open(uow, decision)
            recorded = self._decide(uow, open_, comment)
            moved = move_complaint(
                uow,
                open_.complaint,
                ComplaintStatus.APPROVED,
                operation=self._operation,
                party=Party.ADMIN,
            )
            return self._finish(
                uow, actor, open_, moved, recorded, idempotency_key, event_type="ComplaintApproved"
            )


class RejectComplaint(_ComplaintDecision):
    """A new complaint ends as ``rejected``. A reopened one goes back to ``completed``: the
    earlier outcome stands, and the time to reopen does not start again."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_REJECT
    _outcome = DecisionOutcome.REJECTED
    _operation = Operation.REJECT_COMPLAINT
    _action = "complaint.rejected"

    def execute(
        self, actor: ActorContext, decision: DecisionInput, *, idempotency_key: str
    ) -> DecisionResult:
        actor.require(self.required_permission)
        comment = _comment(decision.comment, required=True)
        with self._open_unit_of_work(actor) as uow:
            stored = self._begin(uow, decision, comment, idempotency_key)
            if stored is not None:
                return self._replay(decision, stored)
            open_ = self._open(uow, decision)
            recorded = self._decide(uow, open_, comment)
            values: dict[str, object] = {}
            if open_.review.kind is ReviewKind.REOPEN:
                target, condition = ComplaintStatus.COMPLETED, Condition.REOPEN_REVIEW
                if open_.complaint.completed_at is None:
                    # The customer said "not fixed" and the admin does not agree.
                    values = {"completed_at": datetime.now(UTC), "closed_by": ClosedBy.ADMIN}
            else:
                target, condition = ComplaintStatus.REJECTED, Condition.INITIAL_REVIEW
            moved = move_complaint(
                uow,
                open_.complaint,
                target,
                operation=self._operation,
                party=Party.ADMIN,
                conditions=(condition,),
                reason=comment,
                values=values,
            )
            return self._finish(
                uow, actor, open_, moved, recorded, idempotency_key, event_type="ComplaintRejected"
            )


class RequestComplaintChanges(_ComplaintDecision):
    """Asks the customer. The admin's comment is the question."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_REQUEST_CHANGES
    _outcome = DecisionOutcome.CHANGES_REQUESTED
    _operation = Operation.REQUEST_COMPLAINT_CHANGES
    _action = "complaint.changes_requested"

    def execute(
        self, actor: ActorContext, decision: DecisionInput, *, idempotency_key: str
    ) -> DecisionResult:
        actor.require(self.required_permission)
        comment = _comment(decision.comment, required=True)
        with self._open_unit_of_work(actor) as uow:
            stored = self._begin(uow, decision, comment, idempotency_key)
            if stored is not None:
                return self._replay(decision, stored)
            open_ = self._open(uow, decision)
            recorded = self._decide(uow, open_, comment)
            moved = move_complaint(
                uow,
                open_.complaint,
                ComplaintStatus.AWAITING_CUSTOMER_INFO,
                operation=self._operation,
                party=Party.ADMIN,
                reason=comment,
            )
            question = uow.information_requests.insert(
                NewInformationRequest(
                    complaint_id=moved.id,
                    kind=InformationRequestKind.COMPLAINT_CLARIFICATION,
                    source=InformationRequestSource.REVIEW_CHANGES_REQUESTED,
                    addressee_user_id=moved.created_by_user_id,
                    addressee_role=Role.CUSTOMER,
                    prompt=comment or "",
                    fields=CLARIFICATION_FIELDS,
                    approval_request_id=open_.review.id,
                )
            )
            return self._finish(
                uow,
                actor,
                open_,
                moved,
                recorded,
                idempotency_key,
                event_type="InformationRequested",
                payload={"information_request_id": str(question.id)},
            )
