"""Cards as the app gets them (Doc 09 §8.3). Type and ID, never the links of the database."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field

from app.api.v1.information_requests.schemas import AnswerValue, InformationRequestDetails
from app.application.conversations.card_views import CardEntity, CardView
from app.application.information_requests.ports import AnsweredQuestion
from app.application.reviews.ports import ReviewRecord
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, ReviewKind
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.enums import CardType, PinnedCardType


class CardEntityOut(BaseModel):
    type: CardEntity
    id: UUID


class AnswerLine(BaseModel):
    key: str
    label: str
    value: AnswerValue | None


class CardAnswer(BaseModel):
    lines: list[AnswerLine] = Field(description="Only what was filled in, in the order asked.")
    answered_by: str
    answered_at: datetime

    @classmethod
    def of(cls, answered: AnsweredQuestion) -> Self:
        given = answered.answers
        return cls(
            lines=[
                AnswerLine(key=spec.key, label=spec.label, value=given[spec.key])
                for spec in answered.fields
                if given.get(spec.key) not in (None, "")
            ],
            answered_by=answered.answered_by,
            answered_at=answered.answered_at,
        )


class InformationRequestCard(BaseModel):
    """A question to the person. They answer it with `POST /information-requests/{id}/responses`,
    in the chat or anywhere else."""

    card_type: Literal[CardType.INFORMATION_REQUEST]
    entity: CardEntityOut
    title: str
    request: InformationRequestDetails | None = Field(
        description="As it is now, with what the person can do. `null` when they may not see it"
        " any more, because the job is no longer theirs."
    )
    answer: CardAnswer | None


class StatusUpdateCard(BaseModel):
    """What happened. The app links to the complaint, and the card has no actions."""

    card_type: Literal[CardType.STATUS_UPDATE]
    entity: CardEntityOut = Field(
        description="The `complaint`, or the customer's request to cancel: `approval_request`."
    )
    title: str
    status: ComplaintStatus | ApprovalStatus = Field(
        description="Of the entity now. It can be newer than what the title says."
    )
    version: int
    summary: str | None = Field(description="Why, in the words of the person who did it.")
    reply: str | None = Field(description="What the organization answered to a request to cancel.")
    reopen_deadline: datetime | None = Field(
        description="Until then the customer can open the completed complaint again."
    )


Card = Annotated[InformationRequestCard | StatusUpdateCard, Field(discriminator="card_type")]


def card_out(view: CardView) -> InformationRequestCard | StatusUpdateCard:
    entity = CardEntityOut(type=view.entity, id=view.entity_id)
    if view.type is CardType.INFORMATION_REQUEST:
        return InformationRequestCard(
            card_type=view.type,
            entity=entity,
            title=view.title,
            request=None if view.question is None else InformationRequestDetails.of(view.question),
            answer=None if view.answer is None else CardAnswer.of(view.answer),
        )
    if view.status is None or view.version is None:
        raise RuntimeError("a status card always has a status")
    return StatusUpdateCard(
        card_type=view.type,
        entity=entity,
        title=view.title,
        status=view.status,
        version=view.version,
        summary=view.summary,
        reply=view.reply,
        reopen_deadline=view.reopen_deadline,
    )


class PinnedCardOut(BaseModel):
    """Something that an admin must decide. They do it on the page of the review."""

    card_type: PinnedCardType
    entity: CardEntityOut
    review_type: ApprovalType
    review_kind: ReviewKind | None
    version: int
    requested_at: datetime
    reason: str | None

    @classmethod
    def of(cls, review: ReviewRecord) -> Self:
        is_assignment = review.approval_type is ApprovalType.ASSIGNMENT_REVIEW
        return cls(
            card_type=PinnedCardType.ASSIGNMENT_REVIEW
            if is_assignment
            else PinnedCardType.APPROVAL_REQUEST,
            entity=CardEntityOut(type=CardEntity.APPROVAL_REQUEST, id=review.id),
            review_type=review.approval_type,
            review_kind=review.kind,
            version=review.version,
            requested_at=review.created_at,
            reason=review.reason,
        )
