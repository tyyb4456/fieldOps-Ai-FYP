"""Cards as the app gets them (Doc 09 §8.3). Type and ID, never the links of the database."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field

from app.api.v1.complaints.schemas import SimilarComplaintOut
from app.api.v1.information_requests.schemas import AnswerValue, InformationRequestDetails
from app.application.conversations.actions import ActionView
from app.application.conversations.card_views import CardEntity, CardView
from app.application.conversations.change_cards import ChangeOnCard, JobOnCard
from app.application.conversations.review_cards import NotEligible, ReviewOnCard, TechnicianOnCard
from app.application.information_requests.ports import AnsweredQuestion
from app.application.reviews.ports import ReviewRecord
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.actions import (
    ActionButton,
    ActionEffect,
    ActionKind,
    ActionState,
    EndReason,
)
from app.domain.conversations.enums import CardType, PinnedCardType
from app.domain.technicians.eligibility import Ineligibility
from app.domain.work_orders.enums import WorkOrderStatus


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


class ReviewOnCardOut(BaseModel):
    """The review that an admin's card decides (ADR 0012)."""

    id: UUID
    type: ApprovalType
    kind: ReviewKind | None
    decision: DecisionOutcome

    @classmethod
    def of(cls, review: ReviewOnCard) -> Self:
        return cls(id=review.id, type=review.type, kind=review.kind, decision=review.decision)


class TechnicianOnCardOut(BaseModel):
    """Whom the card is about: who gets the job, or who loses it."""

    id: UUID
    name: str

    @classmethod
    def of(cls, technician: TechnicianOnCard) -> Self:
        return cls(id=technician.id, name=technician.name)


class NotEligibleOut(BaseModel):
    """As in the `details` of `TECHNICIAN_NOT_ELIGIBLE`."""

    reasons: list[Ineligibility]
    missing_skills: list[str]
    expired_skills: list[str]

    @classmethod
    def of(cls, found: NotEligible) -> Self:
        return cls(
            reasons=list(found.reasons),
            missing_skills=list(found.missing_skills),
            expired_skills=list(found.expired_skills),
        )


class JobOnCardOut(BaseModel):
    """The job of a release, or of a technician's card, as it is now."""

    id: UUID
    reference: str
    status: WorkOrderStatus

    @classmethod
    def of(cls, job: JobOnCard) -> Self:
        return cls(id=job.id, reference=job.reference, status=job.status)


class ChangeOnCardOut(BaseModel):
    field: Literal["priority", "severity", "asset"]
    old: str | None = Field(
        description="The code, or for `asset` the name of the equipment. `null`: there was none."
    )
    new: str

    @classmethod
    def of(cls, change: ChangeOnCard) -> Self:
        return cls.model_validate(change, from_attributes=True)


class PreparedActionOut(BaseModel):
    """What the assistant has prepared. Nothing has happened until the person confirms it."""

    id: UUID
    kind: ActionKind
    title: str
    state: ActionState = Field(
        description="Now. `ended`: it was not confirmed, and `end_reason` says why not."
        " `failed`: it was confirmed, but it did not work, and nothing was changed."
    )
    end_reason: EndReason | None
    error_code: str | None = Field(
        description="With `failed`: the `code` that the form would have got."
    )
    effect: ActionEffect | None = Field(
        description="With `open`: what a click does now. It can change, for example when work has"
        " started. With `done`: what it did."
    )
    complaint_id: UUID | None = Field(
        description="`null` for a new problem, until the person has confirmed it."
    )
    complaint_reference: str | None
    complaint_status: ComplaintStatus | None = Field(description="Of the complaint now.")
    version: int | None = Field(
        description="Of the complaint now, for `decide_review` of the review, and for"
        " `release_assignment` and every card of a technician of the job. Send it as"
        " `expected_version`."
    )
    question: str | None = Field(description="For an answer: what was asked.")
    lines: list[AnswerLine] = Field(description="Exactly what will be saved, or was saved.")
    similar_complaints: list[SimilarComplaintOut] = Field(
        description="Of a new problem that waits. The person confirms that it is another one. Send"
        " their IDs as `seen_similar_complaint_ids`."
    )
    asks_for_account: bool = Field(
        description="The person has several customer accounts and must choose one."
    )
    expires_at: datetime
    closed_at: datetime | None
    allowed_actions: list[ActionButton] = Field(description="Empty when nothing can be done.")
    review: ReviewOnCardOut | None = Field(
        description="Only for `decide_review`: the review, and the decision that a click makes."
        " The click runs the same use case as `POST /reviews/{id}/decision`, or for an"
        " assignment review as `POST /reviews/{id}/assignment-decision`."
    )
    technician: TechnicianOnCardOut | None = Field(
        description="Only when `decide_review` assigns somebody, and for `release_assignment`."
    )
    not_eligible: NotEligibleOut | None = Field(
        description="Why the technician of an assignment cannot take the job: now, with"
        " `end_reason` `technician_not_eligible`, or when it was confirmed, with `error_code`"
        " `TECHNICIAN_NOT_ELIGIBLE`."
    )
    job: JobOnCardOut | None = Field(
        description="For `release_assignment`, where the click runs the same use case as"
        " `POST /work-orders/{id}/release`, and for every card of a technician (ADR 0013):"
        " `report_blocker` as `POST /work-orders/{id}/blockers`, `submit_completion` as"
        " `POST /work-orders/{id}/completion`, and `answer_question` as"
        " `POST /information-requests/{id}/responses`. `add_files`: the app opens its dialog, which"
        " saves the files with `POST /work-orders/{id}/files`, and confirms the card after that."
    )
    said: str | None = Field(
        description="Only of a technician's report or answer: the sentence in which they said"
        " whether the problem is fixed. It is shown so that they can check it, and is not saved"
        " with the report."
    )
    changes: list[ChangeOnCardOut] = Field(
        description="Only for `change_complaint`: all that a click changes. It runs the same use"
        " case as `PATCH /admin/complaints/{id}`."
    )

    @classmethod
    def of(cls, view: ActionView) -> Self:
        return cls(
            id=view.id,
            kind=view.kind,
            title=view.title,
            state=view.state,
            end_reason=view.end_reason,
            error_code=view.error_code,
            effect=view.effect,
            complaint_id=view.complaint_id,
            complaint_reference=view.complaint_reference,
            complaint_status=view.complaint_status,
            version=view.version,
            question=view.question,
            lines=[AnswerLine.model_validate(line, from_attributes=True) for line in view.lines],
            similar_complaints=[SimilarComplaintOut.of(one) for one in view.similar],
            asks_for_account=view.asks_for_whom,
            expires_at=view.expires_at,
            closed_at=view.closed_at,
            allowed_actions=list(view.buttons),
            review=None if view.review is None else ReviewOnCardOut.of(view.review),
            technician=None if view.technician is None else TechnicianOnCardOut.of(view.technician),
            not_eligible=None
            if view.not_eligible is None
            else NotEligibleOut.of(view.not_eligible),
            job=None if view.job is None else JobOnCardOut.of(view.job),
            said=view.said,
            changes=[ChangeOnCardOut.of(change) for change in view.changes],
        )


class ConfirmationCard(BaseModel):
    """The person decides with `POST /conversations/{id}/actions/{action_id}/confirm` or
    `/refuse`. A written "yes" confirms nothing."""

    card_type: Literal[CardType.CONFIRMATION]
    entity: CardEntityOut
    title: str
    action: PreparedActionOut | None = Field(
        description="`null` when the person may not see the complaint any more."
    )


Card = Annotated[
    InformationRequestCard | StatusUpdateCard | ConfirmationCard,
    Field(discriminator="card_type"),
]


def card_out(view: CardView) -> InformationRequestCard | StatusUpdateCard | ConfirmationCard:
    entity = CardEntityOut(type=view.entity, id=view.entity_id)
    if view.type is CardType.INFORMATION_REQUEST:
        return InformationRequestCard(
            card_type=view.type,
            entity=entity,
            title=view.title,
            request=None if view.question is None else InformationRequestDetails.of(view.question),
            answer=None if view.answer is None else CardAnswer.of(view.answer),
        )
    if view.type is CardType.CONFIRMATION:
        return ConfirmationCard(
            card_type=view.type,
            entity=entity,
            title=view.title,
            action=None if view.action is None else PreparedActionOut.of(view.action),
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
