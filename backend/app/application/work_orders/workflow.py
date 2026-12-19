"""The steps that no person takes (Doc 06, ADR 0006 decision 22).

Until Phase 7 a stand-in calls them from outbox events, and after that the AI workflow does.
The key of a step is the ID of its event, so an event that comes twice has one effect. Each
step also checks that the complaint is still where the step expects it.
"""

from datetime import UTC, datetime, timedelta
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.information_requests.ask import ask
from app.application.information_requests.ports import NewInformationRequest
from app.application.lifecycle import (
    AssignmentRound,
    create_work_order,
    move_assignment,
    move_complaint,
    move_work_order,
    open_review,
)
from app.application.permissions import Permission
from app.application.ports import EventPayload, UnitOfWork, UnitOfWorkFactory
from app.application.workflow_runs.ports import Fence
from app.application.workflow_runs.runs import current_run_number
from app.common.exceptions import WorkOrderStateError
from app.domain.approvals.attempts import next_attempt
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
)
from app.domain.information_requests.fields import RESOLUTION_FIELDS
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import questions_for
from app.domain.work_orders.enums import AssignmentStatus, CompletionOutcome, WorkOrderStatus


class WorkflowStep:
    required_permission: ClassVar[Permission]
    _operation: ClassVar[str]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _begin(self, uow: UnitOfWork, key: str, **request: object) -> UUID | None:
        """The earlier result, if this step was already done."""
        stored = uow.idempotency.begin(operation=self._operation, key=key, request=request)
        return None if stored is None else stored.resource_id

    @staticmethod
    def _fenced(uow: UnitOfWork, fence: Fence | None) -> None:
        """Called by the workflow, the step writes only while it holds the run's lease. Called
        after the complaint is locked, so the lock order stays the same."""
        if fence is not None:
            uow.leases.check(fence)

    def _complete(self, uow: UnitOfWork, key: str, resource_id: UUID) -> UUID:
        uow.idempotency.complete(
            operation=self._operation, key=key, resource_id=resource_id, result={}
        )
        uow.commit()
        return resource_id


class CreateWorkOrder(WorkflowStep):
    """After the approval. The skills are a copy: a later change to the asset type does not
    change a job that already exists."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_CREATE
    _operation = "work_order.create"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        idempotency_key: str,
        fence: Fence | None = None,
    ) -> UUID:
        """The ID of the work order."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            done = self._begin(uow, idempotency_key, complaint_id=complaint_id)
            if done is not None:
                return done
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            self._fenced(uow, fence)
            # First the status: it says whether a work order may be created at all.
            moved = move_complaint(
                uow,
                complaint,
                ComplaintStatus.INVESTIGATION_IN_PROGRESS,
                operation=Operation.CREATE_WORK_ORDER,
                party=Party.WORKFLOW,
            )
            work_order = create_work_order(
                uow,
                {
                    "complaint_id": complaint_id,
                    "reference": uow.lifecycle.next_reference("WO"),
                },
                operation=Operation.CREATE_WORK_ORDER,
                party=Party.WORKFLOW,
            )
            asset = (
                None if complaint.asset_id is None else uow.lifecycle.find_asset(complaint.asset_id)
            )
            skills = {} if asset is None else uow.setup.asset_type_skills(asset.asset_type_id)
            if skills:
                uow.work.replace_required_skills(work_order.id, skills)
            uow.audit.record(
                action="work_order.created",
                resource_type="work_order",
                resource_id=work_order.id,
                changes={
                    "complaint_id": complaint_id,
                    "reference": work_order.reference,
                    "required_skills": len(skills),
                    "complaint_status": {"old": complaint.status, "new": moved.status},
                },
            )
            uow.outbox.add(
                event_type="WorkOrderCreated",
                aggregate_type="work_order",
                aggregate_id=work_order.id,
                payload={
                    "work_order_id": str(work_order.id),
                    "complaint_id": str(complaint_id),
                },
            )
            return self._complete(uow, idempotency_key, work_order.id)


class PrepareAssignmentReview(WorkflowStep):
    """Asks an admin who should do the job: for a new work order, after a rejection, and after
    a release. The review exists also when nobody is eligible.

    It counts the rejections since the work order was created or last released. After the cap
    the review asks the admin to choose by hand (ADR 0011 decisions 11, 12)."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE
    _operation = "assignment.prepare_review"

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        idempotency_key: str,
        fence: Fence | None = None,
        recommendation_id: UUID | None = None,
    ) -> UUID:
        """The ID of the review."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            done = self._begin(uow, idempotency_key, complaint_id=complaint_id)
            if done is not None:
                return done
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            self._fenced(uow, fence)
            moved = move_complaint(
                uow,
                complaint,
                ComplaintStatus.PENDING_ASSIGNMENT_APPROVAL,
                operation=Operation.PREPARE_ASSIGNMENT_REVIEW,
                party=Party.WORKFLOW,
            )
            work_order = uow.work.open_for(complaint_id)
            if work_order is None:
                raise RuntimeError("a complaint under investigation always has a work order")
            attempt = next_attempt(len(uow.reviews.assignment_rejections(work_order.id)))
            review = open_review(
                uow,
                complaint_id,
                ApprovalType.ASSIGNMENT_REVIEW,
                operation=Operation.PREPARE_ASSIGNMENT_REVIEW,
                party=Party.WORKFLOW,
                work_order_id=work_order.id,
                assignment=AssignmentRound(
                    attempt=attempt.number,
                    manual_selection=attempt.manual_selection,
                    recommendation_id=recommendation_id,
                ),
            )
            uow.audit.record(
                action="assignment.review_requested",
                resource_type="work_order",
                resource_id=work_order.id,
                changes={
                    "complaint_id": complaint_id,
                    "review_id": review.id,
                    "attempt": attempt.number,
                    "manual_selection": attempt.manual_selection,
                    "recommendation_id": recommendation_id,
                    "status": {"old": complaint.status, "new": moved.status},
                },
            )
            return self._complete(uow, idempotency_key, review.id)


class RequestCompletionDetails(WorkflowStep):
    """Asks the technician for what is missing in a report."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE
    _operation = "information_request.completion_details"

    def execute(
        self,
        actor: ActorContext,
        submission_id: UUID,
        *,
        idempotency_key: str,
        fence: Fence | None = None,
    ) -> UUID:
        """The ID of the question."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            done = self._begin(uow, idempotency_key, submission_id=submission_id)
            if done is not None:
                return done
            submission = uow.work.submission(submission_id)
            complaint_id = uow.work.get(submission.work_order_id).complaint_id
            uow.lifecycle.get(complaint_id, lock=True)
            self._fenced(uow, fence)
            work_order = uow.work.get(submission.work_order_id, lock=True)
            latest = uow.work.latest_submission(work_order.id)
            assignment = uow.work.open_assignment(work_order.id)
            if (
                work_order.status is not WorkOrderStatus.AWAITING_COMPLETION_DETAILS
                or latest is None
                or latest.id != submission_id
                or assignment is None
            ):
                # A complete report came first, or the technician was released.
                raise WorkOrderStateError(details={"current_status": work_order.status})
            question = ask(
                uow,
                NewInformationRequest(
                    complaint_id=complaint_id,
                    work_order_id=work_order.id,
                    kind=InformationRequestKind.COMPLETION_DETAILS,
                    source=InformationRequestSource.COMPLETION_VALIDATION,
                    addressee_user_id=assignment.technician_user_id,
                    addressee_role=Role.TECHNICIAN,
                    prompt="Your report is not complete yet. Please add what is missing.",
                    fields=questions_for(submission.missing_fields),
                    completion_submission_id=submission_id,
                ),
            )
            uow.audit.record(
                action="information_request.created",
                resource_type="information_request",
                resource_id=question.id,
                changes={
                    "kind": question.kind,
                    "complaint_id": complaint_id,
                    "work_order_id": work_order.id,
                    "missing_fields": list(submission.missing_fields),
                },
            )
            uow.outbox.add(
                event_type="InformationRequested",
                aggregate_type="information_request",
                aggregate_id=question.id,
                payload={
                    "information_request_id": str(question.id),
                    "kind": question.kind,
                    "complaint_id": str(complaint_id),
                    "work_order_id": str(work_order.id),
                },
            )
            return self._complete(uow, idempotency_key, question.id)


class FinalizeWorkOrder(WorkflowStep):
    """After an admin accepted the report. It ends the work and asks the customer "Is it
    fixed?" in one transaction: between two, a crash would leave the complaint open forever."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE
    _operation = "work_order.finalize"

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        *,
        idempotency_key: str,
        fence: Fence | None = None,
    ) -> UUID:
        """The ID of the question to the customer."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            done = self._begin(uow, idempotency_key, work_order_id=work_order_id)
            if done is not None:
                return done
            complaint_id = uow.work.get(work_order_id).complaint_id
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            self._fenced(uow, fence)
            work_order = uow.work.get(work_order_id, lock=True)
            submission = uow.work.latest_submission(work_order_id)
            review = None if submission is None else uow.reviews.for_submission(submission.id)
            assignment = uow.work.open_assignment(work_order_id)
            if (
                submission is None
                or review is None
                or review.status is not ApprovalStatus.APPROVED
                or assignment is None
            ):
                raise WorkOrderStateError(details={"current_status": work_order.status})
            conditions = (
                (Condition.OUTCOME_FIXED,)
                if submission.content.outcome is CompletionOutcome.FIXED
                else ()
            )
            now = datetime.now(UTC)
            finished = move_work_order(
                uow,
                work_order,
                WorkOrderStatus.COMPLETED,
                operation=Operation.FINALIZE_WORK_ORDER,
                party=Party.WORKFLOW,
                conditions=conditions,
                values={"completed_at": now},
            )
            move_assignment(
                uow,
                assignment,
                AssignmentStatus.COMPLETED,
                operation=Operation.FINALIZE_WORK_ORDER,
                party=Party.WORKFLOW,
                values={"completed_at": now},
            )
            moved = move_complaint(
                uow,
                complaint,
                ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION,
                operation=Operation.FINALIZE_WORK_ORDER,
                party=Party.WORKFLOW,
                conditions=conditions,
            )
            due_at = now + timedelta(days=uow.lifecycle.settings().confirmation_days)
            question = ask(
                uow,
                NewInformationRequest(
                    complaint_id=complaint_id,
                    work_order_id=work_order_id,
                    kind=InformationRequestKind.RESOLUTION_CONFIRMATION,
                    source=InformationRequestSource.REPORT_ACCEPTED,
                    addressee_user_id=complaint.created_by_user_id,
                    addressee_role=Role.CUSTOMER,
                    prompt="The work is finished. Is the problem fixed?",
                    fields=RESOLUTION_FIELDS,
                    completion_submission_id=submission.id,
                    due_at=due_at,
                ),
            )
            uow.audit.record(
                action="work_order.completed",
                resource_type="work_order",
                resource_id=work_order_id,
                changes={
                    "complaint_id": complaint_id,
                    "submission_id": submission.id,
                    "information_request_id": question.id,
                    "confirmation_due_at": due_at.isoformat(),
                    "status": {"old": work_order.status, "new": finished.status},
                    "complaint_status": {"old": complaint.status, "new": moved.status},
                },
            )
            payload: EventPayload = {
                "complaint_id": str(complaint_id),
                "work_order_id": str(work_order_id),
                "information_request_id": str(question.id),
                "run_number": current_run_number(complaint),
            }
            uow.outbox.add(
                event_type="WorkOrderCompleted",
                aggregate_type="work_order",
                aggregate_id=work_order_id,
                payload=payload,
            )
            uow.outbox.add(
                event_type="InformationRequested",
                aggregate_type="information_request",
                aggregate_id=question.id,
                payload={**payload, "kind": question.kind},
            )
            return self._complete(uow, idempotency_key, question.id)
