"""The assistant prepares an admin's decision about a review (ADR 0012, Parts B and C).

Nothing is decided here: no decision, no status, no audit of a decision and no outbox event. A
card waits in the chat, and only the admin's click decides, with the use case of the review
screen. So a general chat never starts or resumes a workflow by itself.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.conversations.actions import Place, Prepared, put_card
from app.application.conversations.review_cards import (
    TechnicianOnCard,
    decision_effect,
    decision_for,
    review_name,
    technician_on_card,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.reviews.decisions import clean_comment
from app.application.reviews.ports import ReviewRecord
from app.application.reviews.read import visible_types
from app.common.exceptions import InvalidInputError, PermissionDeniedError
from app.domain.approvals.enums import ApprovalType, DecisionOutcome
from app.domain.conversations.actions import OPEN_FOR, ActionKind
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class WantedDecision:
    # None: the one review of the complaint that the admin can decide with this tool.
    review: ApprovalType | None
    decision: DecisionOutcome
    # In the admin's words. Shown whole on the card.
    comment: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class WantedAssignment:
    # Approved: this technician gets the job. Rejected: none of them.
    decision: DecisionOutcome
    technician_id: UUID | None
    comment: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedDecision:
    prepared: Prepared
    # The type of the review, or ``reopen``.
    review: str
    comment: str | None
    technician: TechnicianOnCard | None = None


def check_admin_place(uow: UnitOfWork, place: Place, complaint_id: UUID) -> None:
    """Only an admin's chat, and one about a complaint is only for this complaint."""
    conversation = uow.conversations.get(place.conversation_id)
    if conversation.role is not Role.ADMIN:
        raise PermissionDeniedError()
    if conversation.complaint_id not in (None, complaint_id):
        raise InvalidInputError(
            f"In this chat only complaint {conversation.complaint_reference} can be decided or"
            " changed. For another one, the admin uses a general chat or the page of the"
            " complaint."
        )


class _PrepareDecision:
    """Only in an admin's chat. In a chat about one complaint, only for this complaint."""

    required_permission: ClassVar[Permission]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _prepare(
        self,
        actor: ActorContext,
        place: Place,
        complaint_id: UUID,
        choose: Callable[[Sequence[ReviewRecord]], ReviewRecord],
        outcome: DecisionOutcome,
        *,
        comment: str | None,
        technician_id: UUID | None = None,
    ) -> PreparedDecision:
        with self._open_unit_of_work(actor) as uow:
            check_admin_place(uow, place, complaint_id)
            # Locked, although nothing changes: the card points to it, and a decision on the
            # review screen locks it first too.
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            pending, visible = uow.reviews.pending_for(complaint.id), visible_types(actor)
            review = choose([one for one in pending if one.approval_type in visible])
            use_case = decision_for(review, outcome)
            actor.require(use_case.required_permission)
            comment = clean_comment(comment, required=use_case.comment_required())
            new = NewAction(
                conversation_id=place.conversation_id,
                run_id=place.run_id,
                kind=ActionKind.DECIDE_REVIEW,
                complaint_id=complaint.id,
                approval_request_id=review.id,
                technician_id=technician_id,
                content={
                    "review": review_name(review),
                    "decision": outcome.value,
                    "comment": comment,
                },
                expires_at=datetime.now(UTC) + OPEN_FOR,
            )
            effect = decision_effect(uow, actor, new, complaint)
            technician = None if technician_id is None else technician_on_card(uow, technician_id)
            prepared = put_card(uow, place, new, effect, reference=complaint.reference)
            return PreparedDecision(
                prepared=prepared,
                review=review_name(review),
                comment=comment,
                technician=technician,
            )


class PrepareReviewDecision(_PrepareDecision):
    """Every review but the choice of a technician."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def execute(
        self, actor: ActorContext, place: Place, complaint_id: UUID, wanted: WantedDecision
    ) -> PreparedDecision:
        actor.require(self.required_permission)
        return self._prepare(
            actor,
            place,
            complaint_id,
            lambda pending: self._review(pending, wanted.review),
            wanted.decision,
            comment=wanted.comment,
        )

    @staticmethod
    def _review(pending: Sequence[ReviewRecord], wanted: ApprovalType | None) -> ReviewRecord:
        if wanted is ApprovalType.ASSIGNMENT_REVIEW:
            raise InvalidInputError(
                "Use record_assignment_decision to choose a technician or to reject all of them."
            )
        waiting = [
            review
            for review in pending
            if review.approval_type is not ApprovalType.ASSIGNMENT_REVIEW
        ]
        if wanted is not None:
            waiting = [review for review in waiting if review.approval_type is wanted]
        if not waiting:
            raise InvalidInputError(
                "Nothing of this kind waits for a decision on this complaint."
                if wanted is not None
                else "Nothing waits on this complaint that this tool can decide."
            )
        if len(waiting) > 1:
            names = ", ".join(sorted(review.approval_type.value for review in waiting))
            raise InvalidInputError(
                f"Several reviews wait on this complaint ({names}). Say which one in review.",
                details={"field": "review"},
            )
        return waiting[0]


class PrepareAssignmentDecision(_PrepareDecision):
    """The choice of a technician, or "none of these". The rules check the technician now, and
    again on the click."""

    required_permission: ClassVar[Permission] = Permission.ASSIGNMENT_APPROVE

    def execute(
        self, actor: ActorContext, place: Place, complaint_id: UUID, wanted: WantedAssignment
    ) -> PreparedDecision:
        actor.require(self.required_permission)
        approves = wanted.decision is DecisionOutcome.APPROVED
        if approves and wanted.technician_id is None:
            raise InvalidInputError(
                "Say which technician, with the technician_id from a tool result.",
                details={"field": "technician_id"},
            )
        if not approves and wanted.technician_id is not None:
            raise InvalidInputError(
                "A rejection is about all technicians, so it has no technician_id.",
                details={"field": "technician_id"},
            )
        return self._prepare(
            actor,
            place,
            complaint_id,
            self._review,
            wanted.decision,
            comment=wanted.comment,
            technician_id=wanted.technician_id,
        )

    @staticmethod
    def _review(pending: Sequence[ReviewRecord]) -> ReviewRecord:
        # There is at most one.
        for review in pending:
            if review.approval_type is ApprovalType.ASSIGNMENT_REVIEW:
                return review
        raise InvalidInputError(
            "No technician has to be chosen for this complaint now. If somebody has the job, the"
            " admin releases them first; the choice of another one follows after that."
        )
