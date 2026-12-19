"""An admin's answer to a complaint review (Doc 03 §4.7, Doc 09 §11)."""

from datetime import UTC, datetime
from typing import ClassVar

from app.application.context import ActorContext
from app.application.information_requests.ask import ask
from app.application.information_requests.ports import NewInformationRequest
from app.application.lifecycle import move_complaint
from app.application.permissions import Permission
from app.application.reviews.decisions import (
    DecisionInput,
    DecisionResult,
    ReviewDecision,
    clean_comment,
)
from app.domain.approvals.enums import ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
)
from app.domain.information_requests.fields import CLARIFICATION_FIELDS
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.organizations.enums import Role


class _ComplaintDecision(ReviewDecision):
    _approval_type = ApprovalType.COMPLAINT_REVIEW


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
        comment = clean_comment(decision.comment, required=False)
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
        comment = clean_comment(decision.comment, required=True)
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
        comment = clean_comment(decision.comment, required=True)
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
            question = ask(
                uow,
                NewInformationRequest(
                    complaint_id=moved.id,
                    kind=InformationRequestKind.COMPLAINT_CLARIFICATION,
                    source=InformationRequestSource.REVIEW_CHANGES_REQUESTED,
                    addressee_user_id=moved.created_by_user_id,
                    addressee_role=Role.CUSTOMER,
                    prompt=comment or "",
                    fields=CLARIFICATION_FIELDS,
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
            )
