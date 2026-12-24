"""What a technician does with an assigned job: start, report along the way, and finish.

A technician who waited for the lock on the complaint may have been released in the meantime.
So ``lock_own_work`` reads the assignment again after the lock, and everything here uses it.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.evidence.attach import unique_ids, use_files
from app.application.lifecycle import (
    move_assignment,
    move_complaint,
    move_review,
    move_work_order,
    open_review,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.work_orders.ports import (
    AssignmentRecord,
    NewWorkUpdate,
    SubmissionRecord,
    WorkOrderRecord,
    WorkUpdateRecord,
)
from app.common.exceptions import (
    MissingFieldsError,
    NotFoundError,
    StaleVersionError,
    WorkOrderStateError,
)
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.evidence.enums import FileUse
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import (
    CompletionContent,
    as_facts,
    clean_content,
    missing_fields,
)
from app.domain.work_orders.enums import (
    AssignmentStatus,
    BlockerEnd,
    CompletionOutcome,
    ValidationResult,
    WorkOrderStatus,
)
from app.domain.work_orders.rules import CLOSED_WORK, WORK_UNDER_WAY, check_update

# A customer reads this when finished work answered their request to cancel.
WORK_IS_FINISHED = "The technician reported that the problem is fixed."


@dataclass(frozen=True, slots=True, kw_only=True)
class OwnWork:
    """The locked rows of a job that this technician is responsible for now."""

    complaint: ComplaintRecord
    work_order: WorkOrderRecord
    assignment: AssignmentRecord


def lock_own_work(uow: UnitOfWork, actor: ActorContext, work_order_id: UUID) -> OwnWork:
    complaint_id = uow.work.get(work_order_id).complaint_id
    complaint = uow.lifecycle.get(complaint_id, lock=True)
    # New statements, so they see what was saved while this one waited for the lock.
    work_order = uow.work.get(work_order_id, lock=True)
    if work_order.status in CLOSED_WORK:
        raise WorkOrderStateError(details={"current_status": work_order.status})
    assignment = uow.work.open_assignment(work_order_id)
    if assignment is None or assignment.technician_user_id != actor.user_id:
        raise NotFoundError()
    return OwnWork(complaint=complaint, work_order=work_order, assignment=assignment)


def check_work_order_version(work_order: WorkOrderRecord, expected_version: int) -> None:
    if work_order.version != expected_version:
        raise StaleVersionError(details={"current_version": work_order.version})


def end_questions(
    uow: UnitOfWork, work_order_id: UUID, status: InformationRequestStatus
) -> Sequence[UUID]:
    """Ends the open questions to the technician. At most one per kind can be open."""
    questions = uow.information_requests.page(
        status=InformationRequestStatus.OPEN, work_order_id=work_order_id, limit=10
    )
    for question in questions:
        uow.information_requests.change_status(question.id, status)
    return [question.id for question in questions]


class _TechnicianUseCase:
    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work


class StartWork(_TechnicianUseCase):
    """The technician is on site. From now on, a customer has to ask to cancel."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED
    _operation = "work_order.start"

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        *,
        expected_version: int,
        idempotency_key: str,
    ) -> WorkOrderRecord:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"work_order_id": work_order_id, "expected_version": expected_version},
            )
            if stored is not None:
                return uow.work.get(work_order_id)
            work = lock_own_work(uow, actor, work_order_id)
            check_work_order_version(work.work_order, expected_version)
            now = datetime.now(UTC)
            started = move_work_order(
                uow,
                work.work_order,
                WorkOrderStatus.IN_PROGRESS,
                operation=Operation.START_WORK,
                party=Party.TECHNICIAN,
                # The first start counts, also when this is a second technician.
                values={"started_at": work.work_order.started_at or now},
            )
            move_assignment(
                uow,
                work.assignment,
                AssignmentStatus.ACTIVE,
                operation=Operation.START_WORK,
                party=Party.TECHNICIAN,
                values={"accepted_at": now, "started_at": now},
            )
            move_complaint(
                uow,
                work.complaint,
                ComplaintStatus.IN_PROGRESS,
                operation=Operation.START_WORK,
                party=Party.TECHNICIAN,
            )
            uow.audit.record(
                action="work_order.started",
                resource_type="work_order",
                resource_id=work_order_id,
                changes={
                    "complaint_id": work.complaint.id,
                    "assignment_id": work.assignment.id,
                    "status": {"old": work.work_order.status, "new": started.status},
                },
            )
            uow.outbox.add(
                event_type="WorkStarted",
                aggregate_type="work_order",
                aggregate_id=work_order_id,
                payload={
                    "work_order_id": str(work_order_id),
                    "complaint_id": str(work.complaint.id),
                    "assignment_id": str(work.assignment.id),
                },
            )
            uow.idempotency.complete(
                operation=self._operation,
                key=idempotency_key,
                resource_id=work_order_id,
                result={},
            )
            uow.commit()
            return started


class AddWorkUpdate(_TechnicianUseCase):
    """An observation, a measurement, work that was done, or a note. Never changed later."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED
    _operation = "work_order.add_update"

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        update: NewWorkUpdate,
        *,
        idempotency_key: str,
    ) -> WorkUpdateRecord:
        actor.require(self.required_permission)
        description, unit = check_update(
            update.update_type,
            update.description,
            update.value,
            update.unit,
            update.observed_at,
            now=datetime.now(UTC),
        )
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "work_order_id": work_order_id,
                    "update_type": update.update_type,
                    "description": description,
                    "value": None if update.value is None else str(update.value),
                    "unit": unit,
                    "observed_at": None
                    if update.observed_at is None
                    else update.observed_at.isoformat(),
                },
            )
            if stored is not None:
                # Through the visibility rule: a released technician reads nothing here.
                uow.work.get(work_order_id)
                return next(
                    saved
                    for saved in uow.work.updates(work_order_id)
                    if saved.id == stored.resource_id
                )
            work = lock_own_work(uow, actor, work_order_id)
            if work.work_order.status not in WORK_UNDER_WAY:
                raise WorkOrderStateError(details={"current_status": work.work_order.status})
            saved = uow.work.add_update(
                work_order_id,
                NewWorkUpdate(
                    update_type=update.update_type,
                    description=description,
                    value=update.value,
                    unit=unit,
                    observed_at=update.observed_at,
                ),
            )
            uow.audit.record(
                action="work_order.update_added",
                resource_type="work_order",
                resource_id=work_order_id,
                # Not the text: it may be about people (Doc 03 §12).
                changes={"update_id": saved.id, "update_type": saved.update_type},
            )
            uow.idempotency.complete(
                operation=self._operation, key=idempotency_key, resource_id=saved.id, result={}
            )
            uow.commit()
            return saved


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletionResult:
    work_order_id: UUID
    submission_id: UUID
    submission_version: int
    validation_result: ValidationResult
    missing_fields: Sequence[str]
    status: WorkOrderStatus


def save_report(
    uow: UnitOfWork,
    work: OwnWork,
    content: CompletionContent,
    *,
    evidence_ids: Sequence[UUID] = (),
) -> tuple[SubmissionRecord, ComplaintRecord, WorkOrderRecord]:
    """A new version of the report, and what follows from it. The caller commits.

    A first report may be incomplete: the technician is then asked for the rest. After that,
    only a complete one is accepted.
    """
    missing = missing_fields(content)
    if missing and work.work_order.status is WorkOrderStatus.AWAITING_COMPLETION_DETAILS:
        raise MissingFieldsError(details={"missing_fields": list(missing)})
    submission = uow.work.add_submission(
        work.work_order.id, content, missing_fields=missing, evidence_ids=evidence_ids
    )

    conditions: Collection[Condition]
    if missing:
        conditions = (Condition.COMPLETION_INCOMPLETE,)
        complaint_status = ComplaintStatus.AWAITING_COMPLETION_DETAILS
        work_order_status = WorkOrderStatus.AWAITING_COMPLETION_DETAILS
    else:
        conditions = (Condition.COMPLETION_COMPLETE,)
        complaint_status = ComplaintStatus.PENDING_REPORT_REVIEW
        work_order_status = WorkOrderStatus.PENDING_REPORT_REVIEW
    work_order = move_work_order(
        uow,
        work.work_order,
        work_order_status,
        operation=Operation.SUBMIT_COMPLETION,
        party=Party.TECHNICIAN,
        conditions=conditions,
    )
    complaint = move_complaint(
        uow,
        work.complaint,
        complaint_status,
        operation=Operation.SUBMIT_COMPLETION,
        party=Party.TECHNICIAN,
        conditions=conditions,
    )

    withdrawn: UUID | None = None
    blocker = None
    if not missing:
        # The report says how it went. An incomplete one changes nothing: the work goes on.
        blocker = uow.work.end_blocker(work_order.id, BlockerEnd.REPORTED)
        open_review(
            uow,
            complaint.id,
            ApprovalType.REPORT_REVIEW,
            operation=Operation.SUBMIT_COMPLETION,
            party=Party.TECHNICIAN,
            work_order_id=work_order.id,
            completion_submission_id=submission.id,
        )
        if content.outcome is CompletionOutcome.FIXED:
            withdrawn = _close_cancellation_request(uow, complaint.id)

    uow.audit.record(
        action="work_order.completion_submitted",
        resource_type="work_order",
        resource_id=work_order.id,
        changes={
            "complaint_id": complaint.id,
            "submission_id": submission.id,
            "submission_version": submission.version,
            "validation_result": submission.validation_result,
            "outcome": content.outcome,
            "closed_cancellation_request": withdrawn,
            "ended_blocker": None if blocker is None else blocker.id,
            "status": {"old": work.work_order.status, "new": work_order.status},
        },
    )
    uow.outbox.add(
        event_type="CompletionSubmitted",
        aggregate_type="work_order",
        aggregate_id=work_order.id,
        payload={
            "work_order_id": str(work_order.id),
            "complaint_id": str(complaint.id),
            "submission_id": str(submission.id),
            "validation_result": submission.validation_result,
        },
    )
    return submission, complaint, work_order


def _close_cancellation_request(uow: UnitOfWork, complaint_id: UUID) -> UUID | None:
    """The work is finished, so there is nothing left to cancel. The customer can read why."""
    request = uow.reviews.open_one(complaint_id, ApprovalType.CANCELLATION_REQUEST)
    if request is None:
        return None
    move_review(
        uow,
        request,
        ApprovalStatus.CANCELLED,
        operation=Operation.SUBMIT_COMPLETION,
        party=Party.TECHNICIAN,
        conditions=(Condition.OUTCOME_FIXED,),
        closed_reason=WORK_IS_FINISHED,
    )
    return request.id


class SubmitCompletion(_TechnicianUseCase):
    """The technician's report. Every version is kept."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED
    _operation = "work_order.submit_completion"

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        content: CompletionContent,
        *,
        evidence_ids: Sequence[UUID] = (),
        expected_version: int,
        idempotency_key: str,
    ) -> CompletionResult:
        actor.require(self.required_permission)
        content = clean_content(content)
        files = unique_ids(evidence_ids)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "work_order_id": work_order_id,
                    "expected_version": expected_version,
                    "evidence_ids": files,
                    **as_facts(content),
                },
            )
            if stored is not None and stored.resource_id is not None:
                uow.work.get(work_order_id)
                return _result(
                    uow.work.submission(stored.resource_id),
                    WorkOrderStatus(str(stored.result["status"])),
                )
            submission, work_order = self.submit_in(
                uow,
                actor,
                work_order_id,
                content,
                evidence_ids=files,
                expected_version=expected_version,
            )
            uow.idempotency.complete(
                operation=self._operation,
                key=idempotency_key,
                resource_id=submission.id,
                result={"status": work_order.status},
            )
            uow.commit()
            return _result(submission, work_order.status)

    def submit_in(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        work_order_id: UUID,
        content: CompletionContent,
        *,
        evidence_ids: Sequence[UUID] = (),
        expected_version: int,
    ) -> tuple[SubmissionRecord, WorkOrderRecord]:
        """In the transaction of the caller, for the screen and for a card in a chat."""
        actor.require(self.required_permission)
        work = lock_own_work(uow, actor, work_order_id)
        check_work_order_version(work.work_order, expected_version)
        submission, _, work_order = save_report(
            uow, work, clean_content(content), evidence_ids=evidence_ids
        )
        use_files(
            uow,
            actor,
            evidence_ids,
            complaint_id=work.complaint.id,
            role=Role.TECHNICIAN,
            work_order_id=work_order_id,
            used_for=FileUse.REPORT,
            used_by_id=submission.id,
        )
        # This report answers what was asked, without going through the question.
        end_questions(uow, work_order_id, InformationRequestStatus.CLOSED)
        return submission, work_order


def _result(submission: SubmissionRecord, status: WorkOrderStatus) -> CompletionResult:
    return CompletionResult(
        work_order_id=submission.work_order_id,
        submission_id=submission.id,
        submission_version=submission.version,
        validation_result=submission.validation_result,
        missing_fields=submission.missing_fields,
        status=status,
    )
