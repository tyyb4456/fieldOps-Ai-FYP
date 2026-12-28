"""Cancelling a complaint, and asking an admin to do it (Doc 02 §2.30, Doc 03 §4.18)."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Self
from uuid import UUID

from app.application.complaints.closing import (
    cancel_complaint,
    check_version,
    lock_own_complaint,
)
from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.lifecycle import open_review
from app.application.limits import Limited
from app.application.permissions import Permission
from app.application.ports import EventPayload, StoredResult, UnitOfWork, UnitOfWorkFactory
from app.application.reviews.decisions import clean_comment
from app.application.work_orders.ports import WorkOrderRecord
from app.common.exceptions import (
    CancellationAlreadyRequestedError,
    ComplaintStateError,
    InvalidInputError,
)
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import CancelReason, ComplaintStatus
from app.domain.complaints.rules import ComplaintAction, customer_cancellation
from app.domain.lifecycle import Condition, Operation, Party


class CancelOutcome(StrEnum):
    CANCELLED = "cancelled"
    CANCELLATION_REQUESTED = "cancellation_requested"


@dataclass(frozen=True, slots=True, kw_only=True)
class CancelResult:
    complaint_id: UUID
    result: CancelOutcome
    status: ComplaintStatus
    # The request that an admin decides.
    review_id: UUID | None = None

    @classmethod
    def replay(cls, complaint_id: UUID, stored: StoredResult) -> Self:
        review_id = stored.result.get("review_id")
        return cls(
            complaint_id=complaint_id,
            result=CancelOutcome(str(stored.result["result"])),
            status=ComplaintStatus(str(stored.result["status"])),
            review_id=None if review_id is None else UUID(str(review_id)),
        )


def check_cancellation(
    uow: UnitOfWork, complaint: ComplaintRecord
) -> tuple[ComplaintAction, WorkOrderRecord | None]:
    """What a customer can do now: cancel, or ask an admin. Raises when both are not possible."""
    work_order = uow.work.open_for(complaint.id)
    action = customer_cancellation(
        complaint.status,
        work_started=work_order is not None and work_order.started_at is not None,
    )
    if action is None:
        raise ComplaintStateError(details={"current_status": complaint.status})
    if action is ComplaintAction.ASK_TO_CANCEL:
        waiting = uow.reviews.open_one(complaint.id, ApprovalType.CANCELLATION_REQUEST)
        if waiting is not None:
            raise CancellationAlreadyRequestedError(details={"review_id": str(waiting.id)})
    return action, work_order


def cancel_as_customer(
    uow: UnitOfWork,
    actor: ActorContext,
    complaint_id: UUID,
    *,
    reason: str,
    expected_version: int,
) -> CancelResult:
    """In the transaction of the caller, for the page of the complaint and for a card in a chat."""
    actor.require(Permission.COMPLAINT_CANCEL_OWN)
    reason = clean_comment(reason, required=True) or ""
    complaint = lock_own_complaint(uow, actor, complaint_id)
    action, work_order = check_cancellation(uow, complaint)
    if action is ComplaintAction.ASK_TO_CANCEL:
        # Not refused for an old version: the technician may have started while the customer was
        # writing, and asking overwrites nothing (Doc 03 §9).
        review_id = _ask(uow, complaint, None if work_order is None else work_order.id, reason)
        uow.limits.take(Limited.CANCELLATIONS, actor.user_id)
        return CancelResult(
            complaint_id=complaint_id,
            result=CancelOutcome.CANCELLATION_REQUESTED,
            status=complaint.status,
            review_id=review_id,
        )
    check_version(complaint, expected_version)
    effects = cancel_complaint(
        uow,
        actor,
        complaint,
        operation=Operation.CANCEL_COMPLAINT,
        party=Party.CUSTOMER,
        reason_code=CancelReason.CUSTOMER_REQUEST,
        reason_text=reason,
        conditions=(Condition.WORK_NOT_STARTED,),
    )
    result = _record(uow, effects, reason)
    uow.limits.take(Limited.CANCELLATIONS, actor.user_id)
    return result


def _ask(
    uow: UnitOfWork, complaint: ComplaintRecord, work_order_id: UUID | None, reason: str
) -> UUID:
    review = open_review(
        uow,
        complaint.id,
        ApprovalType.CANCELLATION_REQUEST,
        operation=Operation.CANCEL_COMPLAINT,
        party=Party.CUSTOMER,
        reason=reason,
        work_order_id=work_order_id,
    )
    uow.audit.record(
        action="complaint.cancellation_requested",
        resource_type="complaint",
        resource_id=complaint.id,
        reason=reason,
        changes={"review_id": review.id, "work_order_id": work_order_id},
    )
    return review.id


def _record(
    uow: UnitOfWork,
    effects: tuple[ComplaintRecord, Mapping[str, object], EventPayload],
    reason: str,
) -> CancelResult:
    """For the audit log, and for everybody who must know."""
    complaint, changes, payload = effects
    uow.audit.record(
        action="complaint.cancelled",
        resource_type="complaint",
        resource_id=complaint.id,
        reason=reason,
        changes=changes,
    )
    uow.outbox.add(
        event_type="ComplaintCancelled",
        aggregate_type="complaint",
        aggregate_id=complaint.id,
        payload=payload,
    )
    return CancelResult(
        complaint_id=complaint.id, result=CancelOutcome.CANCELLED, status=complaint.status
    )


class _Cancellation:
    _operation: ClassVar[str]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _finish(self, uow: UnitOfWork, key: str, result: CancelResult) -> CancelResult:
        uow.idempotency.complete(
            operation=self._operation,
            key=key,
            resource_id=result.complaint_id,
            result={
                "result": result.result,
                "status": result.status,
                "review_id": result.review_id,
            },
        )
        uow.commit()
        return result


class CancelComplaint(_Cancellation):
    """By a customer. Before any work has started it is cancelled at once. After that, an admin
    decides, also when the technician was released in the meantime."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CANCEL_OWN
    _operation = "complaint.cancel"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        reason: str,
        expected_version: int,
        idempotency_key: str,
    ) -> CancelResult:
        actor.require(self.required_permission)
        reason = clean_comment(reason, required=True) or ""
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "complaint_id": complaint_id,
                    "reason": reason,
                    "expected_version": expected_version,
                },
            )
            if stored is not None:
                return CancelResult.replay(complaint_id, stored)
            result = cancel_as_customer(
                uow, actor, complaint_id, reason=reason, expected_version=expected_version
            )
            return self._finish(uow, idempotency_key, result)


class CancelComplaintByAdmin(_Cancellation):
    """Also while a technician works on it. The customer can read the reason."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CANCEL
    _operation = "complaint.cancel_by_admin"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        reason: str,
        expected_version: int,
        idempotency_key: str,
    ) -> CancelResult:
        actor.require(self.required_permission)
        reason = clean_comment(reason, required=True) or ""
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "complaint_id": complaint_id,
                    "reason": reason,
                    "expected_version": expected_version,
                },
            )
            if stored is not None:
                return CancelResult.replay(complaint_id, stored)
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            check_version(complaint, expected_version)
            effects = cancel_complaint(
                uow,
                actor,
                complaint,
                operation=Operation.CANCEL_COMPLAINT,
                party=Party.ADMIN,
                reason_code=CancelReason.ADMIN_DECISION,
                reason_text=reason,
            )
            return self._finish(uow, idempotency_key, _record(uow, effects, reason))


class MarkComplaintDuplicate(_Cancellation):
    """Cancels a complaint because another one is about the same problem, and links the two."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CANCEL
    _operation = "complaint.mark_duplicate"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        duplicate_of: UUID,
        reason: str | None = None,
        expected_version: int,
        idempotency_key: str,
    ) -> CancelResult:
        actor.require(self.required_permission)
        reason = clean_comment(reason, required=False)
        if duplicate_of == complaint_id:
            raise InvalidInputError(
                "A complaint is not a duplicate of itself.",
                details={"field": "duplicate_of_complaint_id"},
            )
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "complaint_id": complaint_id,
                    "duplicate_of": duplicate_of,
                    "reason": reason,
                    "expected_version": expected_version,
                },
            )
            if stored is not None:
                return CancelResult.replay(complaint_id, stored)
            # Both are locked, always in the same order. So two admins who mark each as a
            # duplicate of the other do not wait for ever, and only one of them succeeds.
            locked = {
                row_id: uow.lifecycle.get(row_id, lock=True)
                for row_id in sorted((complaint_id, duplicate_of))
            }
            complaint, original = locked[complaint_id], locked[duplicate_of]
            check_version(complaint, expected_version)
            if original.customer_account_id != complaint.customer_account_id:
                raise InvalidInputError(
                    "Choose a complaint of the same customer account.",
                    details={"field": "duplicate_of_complaint_id"},
                )
            if original.status is ComplaintStatus.CANCELLED:
                raise InvalidInputError(
                    "The other complaint is cancelled.",
                    details={"field": "duplicate_of_complaint_id"},
                )
            text = reason or f"Already reported as {original.reference}."
            effects = cancel_complaint(
                uow,
                actor,
                complaint,
                operation=Operation.MARK_COMPLAINT_DUPLICATE,
                party=Party.ADMIN,
                reason_code=CancelReason.DUPLICATE,
                reason_text=text,
                duplicate_of=original.id,
            )
            return self._finish(uow, idempotency_key, _record(uow, effects, text))
