"""Is it fixed? The customer's answer, no answer in time, and reopening (Doc 02 §2.30)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar, Self
from uuid import UUID

from app.application.complaints.closing import (
    CLOSED_WITHOUT_ANSWER,
    check_version,
    complete_complaint,
    lock_own_complaint,
    reopen_complaint,
)
from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.evidence.attach import unique_ids, use_files
from app.application.information_requests.answer import save_answer
from app.application.information_requests.ports import InformationRequestRecord
from app.application.limits import Limited
from app.application.permissions import Permission
from app.application.ports import StoredResult, UnitOfWork, UnitOfWorkFactory
from app.application.reviews.decisions import clean_comment
from app.common.exceptions import ComplaintStateError, ReopenWindowClosedError
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.complaints.rules import reopen_deadline
from app.domain.evidence.enums import FileUse
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestStatus,
    SubmittedVia,
)
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import CompletionOutcome


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolutionResult:
    complaint_id: UUID
    status: ComplaintStatus
    # The reopen review, when the problem is not fixed.
    review_id: UUID | None = None

    @classmethod
    def replay(cls, complaint_id: UUID, stored: StoredResult) -> Self:
        review_id = stored.result.get("review_id")
        return cls(
            complaint_id=complaint_id,
            status=ComplaintStatus(str(stored.result["status"])),
            review_id=None if review_id is None else UUID(str(review_id)),
        )


def _confirmation(uow: UnitOfWork, complaint: ComplaintRecord) -> InformationRequestRecord:
    """The open question "Is it fixed?", locked."""
    if complaint.status is not ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION:
        raise ComplaintStateError(details={"current_status": complaint.status})
    for request in uow.information_requests.page(
        status=InformationRequestStatus.OPEN, complaint_id=complaint.id, limit=10
    ):
        if request.kind is InformationRequestKind.RESOLUTION_CONFIRMATION:
            return uow.information_requests.get(request.id, lock=True)
    raise RuntimeError("a complaint that waits for confirmation always has an open question")


def check_reopening(uow: UnitOfWork, complaint: ComplaintRecord) -> None:
    """Raises when a customer cannot open it again now. While they are asked "Is it fixed?",
    opening it again is the answer to that."""
    if complaint.status is ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION:
        return
    if complaint.status is not ComplaintStatus.COMPLETED:
        raise ComplaintStateError(details={"current_status": complaint.status})
    window_days = uow.lifecycle.settings().reopen_window_days
    deadline = reopen_deadline(
        complaint.status, complaint.completed_at, complaint.closed_by, window_days=window_days
    )
    if deadline is None or complaint.completed_at is None:
        raise ComplaintStateError(
            "An admin decided that this is fixed. Report a new complaint instead.",
            details={"current_status": complaint.status, "hint": "follow_up"},
        )
    if datetime.now(UTC) > deadline:
        raise ReopenWindowClosedError(
            details={
                "completed_at": complaint.completed_at.isoformat(),
                "window_days": window_days,
                "hint": "follow_up",
            }
        )


def reopen_as_customer(
    uow: UnitOfWork,
    actor: ActorContext,
    complaint_id: UUID,
    *,
    reason: str,
    files: Sequence[UUID] = (),
    expected_version: int,
    submitted_via: SubmittedVia,
) -> ResolutionResult:
    """In the transaction of the caller, for the page of the complaint and for a card in a chat."""
    actor.require(Permission.COMPLAINT_RESOLVE_OWN)
    reason = clean_comment(reason, required=True) or ""
    complaint = lock_own_complaint(uow, actor, complaint_id)
    check_version(complaint, expected_version)
    check_reopening(uow, complaint)
    if complaint.status is ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION:
        return _answer(
            uow, actor, complaint, CompletionOutcome.NOT_FIXED, reason, files, submitted_via
        )
    moved, review = reopen_complaint(
        uow, complaint, reason=reason, conditions=(Condition.INSIDE_REOPEN_WINDOW,)
    )
    # They belong to the review, which carries the reason too (Doc 03 §4.18).
    use_files(
        uow,
        actor,
        files,
        complaint_id=complaint.id,
        role=Role.CUSTOMER,
        used_for=FileUse.REOPEN,
        used_by_id=review.id,
    )
    uow.limits.take(Limited.CANCELLATIONS, actor.user_id)
    return ResolutionResult(complaint_id=moved.id, status=moved.status, review_id=review.id)


def _answer(
    uow: UnitOfWork,
    actor: ActorContext,
    complaint: ComplaintRecord,
    outcome: CompletionOutcome,
    comment: str | None,
    files: Sequence[UUID],
    submitted_via: SubmittedVia,
) -> ResolutionResult:
    saved = save_answer(
        uow,
        actor,
        complaint,
        _confirmation(uow, complaint),
        {"outcome": outcome.value, "comment": comment},
        submitted_via=submitted_via,
        evidence_ids=files,
    )
    return ResolutionResult(
        complaint_id=complaint.id, status=saved.complaint.status, review_id=saved.review_id
    )


class _CustomerAnswer:
    _operation: ClassVar[str]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _finish(self, uow: UnitOfWork, key: str, result: ResolutionResult) -> ResolutionResult:
        uow.idempotency.complete(
            operation=self._operation,
            key=key,
            resource_id=result.complaint_id,
            result={"status": result.status, "review_id": result.review_id},
        )
        uow.commit()
        return result


class ConfirmResolution(_CustomerAnswer):
    """The same answer as on the question itself, for the complaint's own screen."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_RESOLVE_OWN
    _operation = "complaint.resolve"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        outcome: CompletionOutcome,
        *,
        comment: str | None = None,
        evidence_ids: Sequence[UUID] = (),
        expected_version: int,
        idempotency_key: str,
    ) -> ResolutionResult:
        actor.require(self.required_permission)
        files = unique_ids(evidence_ids)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "complaint_id": complaint_id,
                    "outcome": outcome,
                    "comment": comment,
                    "evidence_ids": files,
                    "expected_version": expected_version,
                },
            )
            if stored is not None:
                return ResolutionResult.replay(complaint_id, stored)
            complaint = lock_own_complaint(uow, actor, complaint_id)
            check_version(complaint, expected_version)
            result = _answer(uow, actor, complaint, outcome, comment, files, SubmittedVia.FORM)
            return self._finish(uow, idempotency_key, result)


class ReopenComplaint(_CustomerAnswer):
    """The problem is back. Possible until some days after the end, and not at all when an
    admin has decided that it is fixed. Afterwards, a new complaint can follow it up."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_RESOLVE_OWN
    _operation = "complaint.reopen"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        reason: str,
        evidence_ids: Sequence[UUID] = (),
        expected_version: int,
        idempotency_key: str,
    ) -> ResolutionResult:
        actor.require(self.required_permission)
        reason = clean_comment(reason, required=True) or ""
        files = unique_ids(evidence_ids)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "complaint_id": complaint_id,
                    "reason": reason,
                    "evidence_ids": files,
                    "expected_version": expected_version,
                },
            )
            if stored is not None:
                return ResolutionResult.replay(complaint_id, stored)
            result = reopen_as_customer(
                uow,
                actor,
                complaint_id,
                reason=reason,
                files=files,
                expected_version=expected_version,
                submitted_via=SubmittedVia.FORM,
            )
            return self._finish(uow, idempotency_key, result)


class CompleteComplaintByTimeout:
    """Nobody said in time whether it is fixed. It needs no key: an answer that came first, or
    an earlier run, has ended the question, and then nothing happens."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_AUTO_CLOSE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, request_id: UUID, *, now: datetime | None = None
    ) -> bool:
        """Whether this call closed the complaint."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            complaint_id = uow.information_requests.get(request_id).complaint_id
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            request = uow.information_requests.get(request_id, lock=True)
            if (
                request.kind is not InformationRequestKind.RESOLUTION_CONFIRMATION
                or request.status is not InformationRequestStatus.OPEN
                or request.due_at is None
                or request.due_at > (now or datetime.now(UTC))
            ):
                return False
            uow.information_requests.change_status(request.id, InformationRequestStatus.EXPIRED)
            complete_complaint(
                uow,
                complaint,
                closed_by=ClosedBy.SYSTEM_TIMEOUT,
                operation=Operation.COMPLETE_COMPLAINT_BY_TIMEOUT,
                party=Party.SYSTEM,
                information_request_id=request.id,
                reason=CLOSED_WITHOUT_ANSWER,
            )
            uow.commit()
            return True
