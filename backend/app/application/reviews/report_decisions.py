"""An admin's answer to a technician's report (Doc 03 §4.12, ADR 0006 decision 3)."""

from typing import ClassVar

from app.application.context import ActorContext
from app.application.information_requests.ask import ask
from app.application.information_requests.ports import NewInformationRequest
from app.application.lifecycle import move_complaint, move_work_order
from app.application.permissions import Permission
from app.application.ports import UnitOfWork
from app.application.reviews.decisions import (
    DecisionInput,
    DecisionResult,
    OpenReview,
    ReviewDecision,
    clean_comment,
)
from app.application.work_orders.ports import SubmissionRecord
from app.common.exceptions import ReportNotFixedError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
)
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import CORRECTION_FIELDS
from app.domain.work_orders.enums import CompletionOutcome, WorkOrderStatus


class _ReportDecision(ReviewDecision):
    required_permission: ClassVar[Permission] = Permission.REPORT_REVIEW
    _approval_type = ApprovalType.REPORT_REVIEW

    def _submission(self, uow: UnitOfWork, open_: OpenReview) -> SubmissionRecord:
        if open_.review.completion_submission_id is None:
            raise RuntimeError("a report review always has a report")
        return uow.work.submission(open_.review.completion_submission_id)


class AcceptReport(_ReportDecision):
    """The workflow finishes the work order afterwards, from the outbox event."""

    required_permission: ClassVar[Permission] = Permission.REPORT_REVIEW
    _outcome = DecisionOutcome.APPROVED
    _operation = Operation.ACCEPT_REPORT
    _action = "report.accepted"

    def execute(
        self, actor: ActorContext, decision: DecisionInput, *, idempotency_key: str
    ) -> DecisionResult:
        actor.require(self.required_permission)
        comment = clean_comment(decision.comment, required=False)
        with self._open_unit_of_work(actor) as uow:
            stored = self._begin(uow, decision, comment, idempotency_key)
            if stored is not None:
                return self._replay(decision, stored)
            open_ = self._open(uow, decision)
            submission = self._submission(uow, open_)
            if (
                open_.review.status is ApprovalStatus.PENDING
                and submission.content.outcome is not CompletionOutcome.FIXED
            ):
                raise ReportNotFixedError()
            recorded = self._decide(uow, open_, comment, (Condition.OUTCOME_FIXED,))
            return self._finish(
                uow,
                actor,
                open_,
                open_.complaint,
                recorded,
                idempotency_key,
                event_type="ReportAccepted",
                payload={"submission_id": str(submission.id)},
                changes={"work_order_id": submission.work_order_id, "submission": submission.id},
            )


class RequestReportChanges(_ReportDecision):
    """The same technician goes on. The admin's comment is the question to them."""

    required_permission: ClassVar[Permission] = Permission.REPORT_REVIEW
    _outcome = DecisionOutcome.CHANGES_REQUESTED
    _operation = Operation.REQUEST_REPORT_CHANGES
    _action = "report.changes_requested"

    def execute(
        self, actor: ActorContext, decision: DecisionInput, *, idempotency_key: str
    ) -> DecisionResult:
        actor.require(self.required_permission)
        comment = clean_comment(decision.comment, required=True)
        with self._open_unit_of_work(actor) as uow:
            stored = self._begin(uow, decision, comment, idempotency_key)
            if stored is not None:
                return self._replay(decision, stored)
            open_ = self._open(uow, decision)
            submission = self._submission(uow, open_)
            recorded = self._decide(uow, open_, comment)
            work_order = uow.work.get(submission.work_order_id, lock=True)
            assignment = uow.work.open_assignment(work_order.id)
            if assignment is None:
                raise RuntimeError("a report under review always has its technician")
            move_work_order(
                uow,
                work_order,
                WorkOrderStatus.IN_PROGRESS,
                operation=self._operation,
                party=Party.ADMIN,
            )
            # The comment is for the technician. Customers read the history, so it is not there.
            moved = move_complaint(
                uow,
                open_.complaint,
                ComplaintStatus.IN_PROGRESS,
                operation=self._operation,
                party=Party.ADMIN,
            )
            question = ask(
                uow,
                NewInformationRequest(
                    complaint_id=moved.id,
                    work_order_id=work_order.id,
                    kind=InformationRequestKind.REPORT_CORRECTION,
                    source=InformationRequestSource.REPORT_REVIEW_CHANGES_REQUESTED,
                    addressee_user_id=assignment.technician_user_id,
                    addressee_role=Role.TECHNICIAN,
                    prompt=comment or "",
                    fields=CORRECTION_FIELDS,
                    approval_request_id=open_.review.id,
                ),
            )
            return self._finish(
                uow,
                actor,
                open_,
                moved,
                recorded,
                idempotency_key,
                event_type="InformationRequested",
                payload={"information_request_id": str(question.id), "kind": question.kind},
                changes={"work_order_id": work_order.id, "submission": submission.id},
            )
