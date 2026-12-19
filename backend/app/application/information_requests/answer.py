"""Reading, answering, and cancelling information requests (Doc 03 §4.16, Doc 09 §10.5)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.complaints.closing import complete_complaint, reopen_complaint
from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.evidence.attach import unique_ids, use_files
from app.application.information_requests.actions import for_reader, is_addressee
from app.application.information_requests.ports import InformationRequestRecord
from app.application.lifecycle import move_complaint, open_review
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.reviews.ports import ReviewRecord
from app.application.work_orders.technician import lock_own_work, save_report
from app.common.exceptions import (
    InformationRequestNotOpenError,
    InvalidInputError,
    InvalidTransitionError,
    MissingFieldsError,
    PermissionDeniedError,
)
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.evidence.enums import FileUse
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestStatus,
    SubmittedVia,
)
from app.domain.information_requests.fields import Answers, check_answers
from app.domain.information_requests.rules import can_be_cancelled
from app.domain.lifecycle import Operation, Party
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import missing_fields, with_answers
from app.domain.work_orders.enums import CompletionOutcome


class ListInformationRequests:
    required_permission: ClassVar[Permission] = Permission.INFORMATION_REQUEST_READ

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        *,
        status: InformationRequestStatus | None = None,
        addressee: Role | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[InformationRequestRecord]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            page = uow.information_requests.page(
                status=status, addressee=addressee, after_id=after_id, limit=limit
            )
            return [for_reader(actor, request) for request in page]


class GetInformationRequest:
    required_permission: ClassVar[Permission] = Permission.INFORMATION_REQUEST_READ

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, request_id: UUID) -> InformationRequestRecord:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return for_reader(actor, uow.information_requests.get(request_id))


@dataclass(frozen=True, slots=True, kw_only=True)
class AnswerResult:
    request_id: UUID
    response_id: UUID
    status: InformationRequestStatus
    complaint_id: UUID
    complaint_status: ComplaintStatus


def _lock(uow: UnitOfWork, request_id: UUID) -> tuple[ComplaintRecord, InformationRequestRecord]:
    """The complaint first, as everywhere, and then the request as it is now."""
    complaint_id = uow.information_requests.get(request_id).complaint_id
    complaint = uow.lifecycle.get(complaint_id, lock=True)
    request = uow.information_requests.get(request_id, lock=True)
    if request.status is not InformationRequestStatus.OPEN:
        raise InformationRequestNotOpenError(details={"current_status": request.status})
    return complaint, request


def _back_to_review(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    request: InformationRequestRecord,
    *,
    operation: Operation,
    party: Party,
) -> tuple[ComplaintRecord, ReviewRecord]:
    """The same review again, as a new version: a reopened complaint stays a reopen review."""
    moved = move_complaint(
        uow, complaint, ComplaintStatus.PENDING_ADMIN_REVIEW, operation=operation, party=party
    )
    if request.approval_request_id is None:
        raise RuntimeError("a clarification always comes from a review")
    earlier = uow.reviews.get(request.approval_request_id)
    review = open_review(
        uow,
        complaint.id,
        ApprovalType.COMPLAINT_REVIEW,
        operation=operation,
        party=party,
        kind=earlier.kind,
        reason=earlier.reason,
        work_order_id=earlier.work_order_id,
        completion_submission_id=earlier.completion_submission_id,
    )
    return moved, review


def _save_correction(
    uow: UnitOfWork,
    actor: ActorContext,
    request: InformationRequestRecord,
    answers: Answers,
) -> ComplaintRecord:
    """The report that the question is about, with the answers in place, as a new version."""
    if request.work_order_id is None:
        raise RuntimeError("a question to a technician always has a work order")
    work = lock_own_work(uow, actor, request.work_order_id)
    submission_id = request.completion_submission_id
    if submission_id is None and request.approval_request_id is not None:
        submission_id = uow.reviews.get(request.approval_request_id).completion_submission_id
    if submission_id is None:
        raise RuntimeError("a question to a technician always has a report")
    if not answers:
        raise InvalidInputError("Answer at least one question.", details={"field": "answers"})
    content = with_answers(uow.work.submission(submission_id).content, answers)
    missing = missing_fields(content)
    if missing:
        # For example "not fixed" without the reason.
        raise MissingFieldsError(details={"missing_fields": list(missing)})
    _, complaint, _ = save_report(uow, work, content)
    return complaint


def _resolve(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    request: InformationRequestRecord,
    answers: Answers,
) -> tuple[ComplaintRecord, UUID | None]:
    """The answer to "Is it fixed?"."""
    if answers["outcome"] == CompletionOutcome.FIXED:
        completed = complete_complaint(
            uow,
            complaint,
            closed_by=ClosedBy.CUSTOMER,
            operation=Operation.CONFIRM_RESOLUTION,
            party=Party.CUSTOMER,
            information_request_id=request.id,
        )
        return completed, None
    if "comment" not in answers:
        raise MissingFieldsError(details={"missing_fields": ["comment"]})
    moved, review = reopen_complaint(uow, complaint, reason=str(answers["comment"]))
    return moved, review.id


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedAnswer:
    response_id: UUID
    complaint: ComplaintRecord
    # The review that follows from the answer.
    review_id: UUID | None


def save_answer(
    uow: UnitOfWork,
    actor: ActorContext,
    complaint: ComplaintRecord,
    request: InformationRequestRecord,
    answers: Mapping[str, object],
    *,
    submitted_via: SubmittedVia,
    evidence_ids: Sequence[UUID] = (),
) -> SavedAnswer:
    """The answer and everything that follows from it. The caller has locked both rows, has
    checked that this person may answer, and commits. ``evidence_ids`` are drafts of the person
    who answers, from their side: the customer's, or the technician's job."""
    accepted = check_answers(request.fields, answers)
    response_id = uow.information_requests.add_response(
        request, answers=accepted, submitted_via=submitted_via, evidence_ids=evidence_ids
    )
    not_fixed = accepted.get("outcome") == CompletionOutcome.NOT_FIXED
    use_files(
        uow,
        actor,
        evidence_ids,
        complaint_id=complaint.id,
        role=request.addressee_role,
        work_order_id=request.work_order_id if request.addressee_role is Role.TECHNICIAN else None,
        used_for=FileUse.NOT_FIXED if not_fixed else FileUse.ANSWER,
        used_by_id=response_id,
    )
    uow.information_requests.change_status(request.id, InformationRequestStatus.ANSWERED)
    review_id: UUID | None = None
    if request.kind is InformationRequestKind.COMPLAINT_CLARIFICATION:
        moved, review = _back_to_review(
            uow,
            complaint,
            request,
            operation=Operation.SUBMIT_INFORMATION_RESPONSE,
            party=Party.CUSTOMER,
        )
        review_id = review.id
    elif request.kind is InformationRequestKind.RESOLUTION_CONFIRMATION:
        moved, review_id = _resolve(uow, complaint, request, accepted)
    else:
        moved = _save_correction(uow, actor, request, accepted)
    uow.audit.record(
        action="information_request.answered",
        resource_type="information_request",
        resource_id=request.id,
        changes={
            "response_id": response_id,
            "complaint_id": complaint.id,
            "status": {"old": complaint.status, "new": moved.status},
        },
    )
    uow.outbox.add(
        event_type="InformationRequestAnswered",
        aggregate_type="information_request",
        aggregate_id=request.id,
        payload={
            "information_request_id": str(request.id),
            "kind": request.kind,
            "complaint_id": str(complaint.id),
            "work_order_id": None if request.work_order_id is None else str(request.work_order_id),
            "review_id": None if review_id is None else str(review_id),
        },
    )
    return SavedAnswer(response_id=response_id, complaint=moved, review_id=review_id)


def submit_answer(
    uow: UnitOfWork,
    actor: ActorContext,
    request_id: UUID,
    answers: Mapping[str, object],
    *,
    submitted_via: SubmittedVia,
    evidence_ids: Sequence[UUID] = (),
) -> tuple[InformationRequestRecord, SavedAnswer]:
    """In the transaction of the caller, for a form and for a card in a chat."""
    actor.require(Permission.INFORMATION_REQUEST_RESPOND)
    complaint, request = _lock(uow, request_id)
    # An admin sees every request, but cannot answer for someone else.
    if not is_addressee(actor, request):
        raise PermissionDeniedError()
    if request.kind is InformationRequestKind.RESOLUTION_CONFIRMATION:
        actor.require(Permission.COMPLAINT_RESOLVE_OWN)
    return request, save_answer(
        uow,
        actor,
        complaint,
        request,
        answers,
        submitted_via=submitted_via,
        evidence_ids=evidence_ids,
    )


class SubmitInformationResponse:
    """Only complete answers are stored. What is missing is in ``details.missing_fields``."""

    required_permission: ClassVar[Permission] = Permission.INFORMATION_REQUEST_RESPOND
    _operation = "information_request.respond"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        request_id: UUID,
        answers: Mapping[str, object],
        *,
        evidence_ids: Sequence[UUID] = (),
        submitted_via: SubmittedVia = SubmittedVia.FORM,
        idempotency_key: str,
    ) -> AnswerResult:
        actor.require(self.required_permission)
        files = unique_ids(evidence_ids)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"request_id": request_id, "answers": dict(answers), "evidence_ids": files},
            )
            if stored is not None and stored.resource_id is not None:
                return AnswerResult(
                    request_id=request_id,
                    response_id=stored.resource_id,
                    status=InformationRequestStatus.ANSWERED,
                    complaint_id=UUID(str(stored.result["complaint_id"])),
                    complaint_status=ComplaintStatus(str(stored.result["complaint_status"])),
                )
            request, saved = submit_answer(
                uow,
                actor,
                request_id,
                answers,
                submitted_via=submitted_via,
                evidence_ids=files,
            )
            uow.idempotency.complete(
                operation=self._operation,
                key=idempotency_key,
                resource_id=saved.response_id,
                result={
                    "complaint_id": request.complaint_id,
                    "complaint_status": saved.complaint.status,
                },
            )
            uow.commit()
            return AnswerResult(
                request_id=request.id,
                response_id=saved.response_id,
                status=InformationRequestStatus.ANSWERED,
                complaint_id=request.complaint_id,
                complaint_status=saved.complaint.status,
            )


class CancelInformationRequest:
    """The admin no longer needs the answer. A question to the customer gives the complaint
    back for review. A question to the technician changes nothing else: they can still send
    their report. The question "Is it fixed?" ends only with an answer or after its time."""

    required_permission: ClassVar[Permission] = Permission.INFORMATION_REQUEST_CREATE
    _operation = "information_request.cancel"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, request_id: UUID, *, reason: str, idempotency_key: str
    ) -> InformationRequestRecord:
        actor.require(self.required_permission)
        reason = reason.strip()
        if not reason:
            raise InvalidInputError("A reason is required.", details={"field": "reason"})
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"request_id": request_id, "reason": reason},
            )
            if stored is not None:
                return uow.information_requests.get(request_id)

            complaint, request = _lock(uow, request_id)
            if not can_be_cancelled(request.kind):
                raise InvalidTransitionError("This question cannot be cancelled.")
            cancelled = uow.information_requests.change_status(
                request.id, InformationRequestStatus.CANCELLED
            )
            moved = complaint
            if request.kind is InformationRequestKind.COMPLAINT_CLARIFICATION:
                moved, _ = _back_to_review(
                    uow,
                    complaint,
                    request,
                    operation=Operation.CANCEL_INFORMATION_REQUEST,
                    party=Party.ADMIN,
                )
            uow.audit.record(
                action="information_request.cancelled",
                resource_type="information_request",
                resource_id=request.id,
                reason=reason,
                changes={
                    "complaint_id": complaint.id,
                    "status": {"old": complaint.status, "new": moved.status},
                },
            )
            # A workflow may wait for the answer (Doc 06 §6.4).
            uow.outbox.add(
                event_type="InformationRequestCancelled",
                aggregate_type="information_request",
                aggregate_id=request.id,
                payload={
                    "information_request_id": str(request.id),
                    "kind": request.kind,
                    "complaint_id": str(complaint.id),
                    "work_order_id": None
                    if request.work_order_id is None
                    else str(request.work_order_id),
                },
            )
            uow.idempotency.complete(
                operation=self._operation,
                key=idempotency_key,
                resource_id=request.id,
                result={},
            )
            uow.commit()
            return cancelled
