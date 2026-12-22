"""The assistant prepares an admin's decision about a review (ADR 0012, Part B).

Nothing is decided here: no decision, no status, no audit of a decision and no outbox event. A
card waits in the chat, and only the admin's click decides, with the use case of the review
screen. So a general chat never starts or resumes a workflow by itself.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.conversations.actions import Place, Prepared, put_card
from app.application.conversations.review_cards import (
    decision_effect,
    decision_for,
    review_name,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.reviews.decisions import clean_comment
from app.application.reviews.ports import ReviewRecord
from app.application.reviews.read import visible_types
from app.common.exceptions import InvalidInputError, PermissionDeniedError
from app.domain.approvals.enums import ApprovalType, DecisionOutcome
from app.domain.conversations.actions import OPEN_FOR, ActionKind
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class WantedDecision:
    # None: the one review of the complaint that the admin can decide here.
    review: ApprovalType | None
    decision: DecisionOutcome
    # In the admin's words. Shown whole on the card.
    comment: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedDecision:
    prepared: Prepared
    # The type of the review, or ``reopen``.
    review: str
    comment: str | None


class PrepareReviewDecision:
    """Only in an admin's chat. In a chat about one complaint, only for this complaint."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, place: Place, complaint_id: UUID, wanted: WantedDecision
    ) -> PreparedDecision:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(place.conversation_id)
            if conversation.role is not Role.ADMIN:
                raise PermissionDeniedError()
            if conversation.complaint_id not in (None, complaint_id):
                raise InvalidInputError(
                    f"In this chat only complaint {conversation.complaint_reference} can be"
                    " decided. For another one, the admin uses a general chat or the page of the"
                    " review."
                )
            # Locked, although nothing changes: the card points to it, and a decision on the
            # review screen locks it first too.
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            review = self._review(
                uow.reviews.pending_for(complaint.id), visible_types(actor), wanted.review
            )
            use_case = decision_for(review, wanted.decision)
            actor.require(use_case.required_permission)
            comment = clean_comment(wanted.comment, required=use_case.comment_required())
            new = NewAction(
                conversation_id=conversation.id,
                run_id=place.run_id,
                kind=ActionKind.DECIDE_REVIEW,
                complaint_id=complaint.id,
                approval_request_id=review.id,
                content={
                    "review": review_name(review),
                    "decision": wanted.decision.value,
                    "comment": comment,
                },
                expires_at=datetime.now(UTC) + OPEN_FOR,
            )
            effect = decision_effect(uow, actor, new, complaint)
            prepared = put_card(uow, place, new, effect, reference=complaint.reference)
            return PreparedDecision(prepared=prepared, review=review_name(review), comment=comment)

    @staticmethod
    def _review(
        pending: Sequence[ReviewRecord],
        visible: set[ApprovalType],
        wanted: ApprovalType | None,
    ) -> ReviewRecord:
        waiting = [
            review
            for review in pending
            if review.approval_type in visible
            and review.approval_type is not ApprovalType.ASSIGNMENT_REVIEW
        ]
        if wanted is ApprovalType.ASSIGNMENT_REVIEW:
            raise InvalidInputError(
                "A technician is chosen on the page of the review. The assistant cannot prepare"
                " that yet."
            )
        if wanted is not None:
            waiting = [review for review in waiting if review.approval_type is wanted]
        if not waiting:
            raise InvalidInputError(
                "Nothing of this kind waits for a decision on this complaint."
                if wanted is not None
                else "Nothing waits for a decision on this complaint that can be made here."
            )
        if len(waiting) > 1:
            names = ", ".join(sorted(review.approval_type.value for review in waiting))
            raise InvalidInputError(
                f"Several reviews wait on this complaint ({names}). Say which one in review.",
                details={"field": "review"},
            )
        return waiting[0]
