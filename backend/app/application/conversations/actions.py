"""What the assistant prepares and the person confirms (ADR 0010 decision 4, ADR 0012).

A tool only prepares: it saves what should happen, and posts a card. A click on the card runs the
same code as the page of the complaint, without a model. That change and the new state of the
card are one transaction, so a card never says something that has not happened.

A technician's cards are about one of their jobs (ADR 0013): ``technician_cards``.

Locks are taken in the order of all conversations: the complaint, the conversation, the run.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import ClassVar, cast
from uuid import UUID, uuid4

from app.application.complaints.cancel import (
    CancelOutcome,
    cancel_as_customer,
    check_cancellation,
)
from app.application.complaints.closing import check_version
from app.application.complaints.create import SimilarComplaint, lock_for_report
from app.application.complaints.ports import ComplaintRecord
from app.application.complaints.resolution import check_reopening, reopen_as_customer
from app.application.context import ActorContext
from app.application.conversations.action_ports import ActionRecord, NewAction
from app.application.conversations.change_cards import (
    ChangeOnCard,
    JobOnCard,
    change_effect,
    change_from_card,
    changes_on_card,
    is_released,
    job_on_card,
    release_effect,
    release_from_card,
)
from app.application.conversations.ports import CardLink, ConversationRecord, NewMessage
from app.application.conversations.reports import (
    SavedLine,
    account_of,
    create_from,
    new_complaint,
    read_report,
)
from app.application.conversations.review_cards import (
    NotEligible,
    ReviewOnCard,
    TechnicianOnCard,
    decide_from_card,
    decision_effect,
    decision_lines,
    is_decided,
    not_eligible,
    review_on_card,
    technician_on_card,
)
from app.application.conversations.technician_cards import (
    added_files,
    change_job,
    job_effect,
    job_lines,
    job_reference,
    said_on_card,
    why_job_card_ended,
)
from app.application.information_requests.actions import is_addressee
from app.application.information_requests.answer import submit_answer
from app.application.information_requests.ports import InformationRequestRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.reviews.decisions import clean_comment
from app.common.exceptions import (
    AppError,
    ConflictError,
    ConversationReadOnlyError,
    InformationRequestNotOpenError,
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
    PermissionDeniedError,
    PreparedActionNotOpenError,
    TechnicianNotEligibleError,
)
from app.domain.complaints.enums import ComplaintStatus
from app.domain.complaints.rules import ComplaintAction
from app.domain.conversations.actions import (
    OPEN_FOR,
    ActionButton,
    ActionEffect,
    ActionKind,
    ActionState,
    ActionStatus,
    EndReason,
    action_title,
    state_of,
)
from app.domain.conversations.enums import CardType, MessageType, RunEventType
from app.domain.conversations.rules import ConversationAction
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestStatus,
    SubmittedVia,
)
from app.domain.information_requests.fields import chat_answers, check_answers
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import CompletionOutcome

# Cards that the assistant reads again, so that it knows what became of them.
NEWEST = 3

# --- What a click does now ----------------------------------------------------------------


def _effect(
    uow: UnitOfWork,
    actor: ActorContext,
    action: NewAction,
    complaint: ComplaintRecord,
    question: InformationRequestRecord | None,
) -> ActionEffect:
    """Raises when it is not possible. The use cases check again."""
    if action.kind is ActionKind.DECIDE_REVIEW:
        return decision_effect(uow, actor, action, complaint)
    if action.kind is ActionKind.RELEASE_ASSIGNMENT:
        return release_effect(uow, actor, action, complaint)
    if action.kind is ActionKind.CHANGE_COMPLAINT:
        return change_effect(uow, actor, action, complaint)
    if action.work_order_id is not None:
        return job_effect(uow, actor, action, question)
    if complaint.customer_account_id not in actor.account_ids:
        raise PermissionDeniedError()
    if action.kind is ActionKind.CANCEL_COMPLAINT:
        possible, _ = check_cancellation(uow, complaint)
        return (
            ActionEffect.CANCELLATION_REQUESTED
            if possible is ComplaintAction.ASK_TO_CANCEL
            else ActionEffect.CANCELLED
        )
    if action.kind is ActionKind.REOPEN_COMPLAINT:
        check_reopening(uow, complaint)
        return ActionEffect.REOPENED
    if question is None or question.status is not InformationRequestStatus.OPEN:
        raise InformationRequestNotOpenError()
    if not is_addressee(actor, question):
        raise PermissionDeniedError()
    return _effect_of_answer(question, action.content)


def _effect_of_answer(
    question: InformationRequestRecord, content: Mapping[str, object]
) -> ActionEffect:
    if question.kind is not InformationRequestKind.RESOLUTION_CONFIRMATION:
        return ActionEffect.ANSWERED
    is_fixed = _answers(content).get("outcome") == CompletionOutcome.FIXED
    return ActionEffect.COMPLETED if is_fixed else ActionEffect.REOPENED


def _answers(content: Mapping[str, object]) -> Mapping[str, object]:
    return cast("Mapping[str, object]", content["answers"])


# --- Reading ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class ActionView:
    id: UUID
    kind: ActionKind
    title: str
    state: ActionState
    end_reason: EndReason | None
    error_code: str | None
    # What a click does now, or has done. None when nothing happens any more.
    effect: ActionEffect | None
    # The next four are of the complaint now. A new problem has none before the click.
    complaint_id: UUID | None
    complaint_reference: str | None
    complaint_status: ComplaintStatus | None
    # It is sent with the click.
    version: int | None
    # Of an answer: what our team has asked.
    question: str | None
    lines: Sequence[SavedLine]
    expires_at: datetime
    closed_at: datetime | None
    created_at: datetime
    buttons: tuple[ActionButton, ...]
    # Of a new problem. The click says that it is another one than these, and names them.
    similar: Sequence[SimilarComplaint] = ()
    # The person has several accounts and must choose one with the click.
    asks_for_whom: bool = False
    # Of an admin's decision: the review. Then ``version`` is the review's.
    review: ReviewOnCard | None = None
    # Of an assignment or a release.
    technician: TechnicianOnCard | None = None
    # Of an assignment that is, or was, not possible.
    not_eligible: NotEligible | None = None
    # Of a release, and of every card of a technician: the job. Then ``version`` is the job's.
    job: JobOnCard | None = None
    # Of a technician's report or answer: the sentence in which they said whether it is fixed. It
    # is not a part of what is saved.
    said: str | None = None
    # Of a change of the complaint.
    changes: Sequence[ChangeOnCard] = ()


def _lines(action: ActionRecord, question: InformationRequestRecord | None) -> Sequence[SavedLine]:
    if action.kind is ActionKind.CHANGE_COMPLAINT:
        return []  # ``changes`` has the old and the new values.
    if question is None:
        return [SavedLine(key="reason", label="Reason", value=action.content["reason"])]
    given = _answers(action.content)
    return [
        SavedLine(key=spec.key, label=spec.label, value=given[spec.key])
        for spec in question.fields
        if spec.key in given
    ]


def read_actions(
    uow: UnitOfWork,
    actor: ActorContext,
    conversation: ConversationRecord,
    action_ids: Collection[UUID],
) -> Mapping[UUID, ActionView]:
    """Without those about a complaint that the person may not see any more. ``uow`` and
    ``actor`` are limited to the role of the conversation."""
    now = datetime.now(UTC)
    views = {}
    complaints: dict[UUID, ComplaintRecord | None] = {}
    actions = uow.prepared_actions.find(action_ids)
    questions = uow.information_requests.visible(
        [one.information_request_id for one in actions.values() if one.information_request_id]
    )
    for action in actions.values():
        if action.kind is ActionKind.CREATE_COMPLAINT:
            view = _read_new_problem(uow, actor, conversation, action, now=now)
            if view is not None:
                views[action.id] = view
            continue
        complaint_id = _complaint_of(action)
        if complaint_id not in complaints:
            try:
                complaints[complaint_id] = uow.lifecycle.get(complaint_id)
            except NotFoundError:
                complaints[complaint_id] = None
        complaint = complaints[complaint_id]
        question = (
            None
            if action.information_request_id is None
            else questions.get(action.information_request_id)
        )
        if complaint is None or (action.kind is ActionKind.ANSWER_QUESTION and question is None):
            continue
        job = None
        if action.work_order_id is not None:
            try:
                job = job_reference(uow, action)
            except NotFoundError:
                continue  # Somebody else has the job now, or nobody.
        effect, why_not, refused = action.result, EndReason.NOT_POSSIBLE, action.error_details
        if action.status is ActionStatus.OPEN and now < action.expires_at:
            try:
                effect = _effect(uow, actor, action, complaint, question)
            except (ConflictError, PermissionDeniedError) as error:
                effect = None
                why_not = _why_not(uow, action, error, question)
                if isinstance(error, TechnicianNotEligibleError):
                    refused = error.details
        view = _view_of(
            conversation,
            action,
            complaint,
            effect,
            now=now,
            question=None if question is None else question.prompt,
            lines=job_lines(uow, actor, action)
            if job is not None and question is None
            else decision_lines(action.content)
            if action.kind is ActionKind.DECIDE_REVIEW
            else _lines(action, question),
            why_not=why_not,
            job=None if job is None else job.reference,
        )
        views[action.id] = (
            _for_admin(uow, action, view, refused)
            if job is None
            else replace(view, version=job.version, job=job, said=said_on_card(action.content))
        )
    return views


def _why_not(
    uow: UnitOfWork,
    action: ActionRecord,
    error: AppError,
    question: InformationRequestRecord | None,
) -> EndReason:
    """Why a card that waits cannot be confirmed any more."""
    if action.work_order_id is not None:
        return why_job_card_ended(uow, action, question)
    if action.kind is ActionKind.DECIDE_REVIEW:
        if isinstance(error, TechnicianNotEligibleError):
            return EndReason.TECHNICIAN_NOT_ELIGIBLE
        if is_decided(uow, action.approval_request_id):
            return EndReason.DECIDED_ELSEWHERE
    if action.kind is ActionKind.RELEASE_ASSIGNMENT and is_released(uow, action.assignment_id):
        return EndReason.RELEASED_ELSEWHERE
    return EndReason.NOT_POSSIBLE


def _for_admin(
    uow: UnitOfWork,
    action: ActionRecord,
    view: ActionView,
    refused: Mapping[str, object] | None,
) -> ActionView:
    """What only an admin's cards have, as it is now. The version is the one of what the click
    changes: the review, the job, or the complaint."""
    if action.kind is ActionKind.DECIDE_REVIEW:
        review = review_on_card(uow, action.approval_request_id, action.content)
        return replace(
            view,
            version=review.version,
            review=review,
            technician=None
            if action.technician_id is None
            else technician_on_card(uow, action.technician_id),
            not_eligible=None if refused is None else not_eligible(refused),
        )
    if action.kind is ActionKind.RELEASE_ASSIGNMENT:
        assignment, job = job_on_card(uow, action.assignment_id)
        return replace(
            view,
            version=job.version,
            job=job,
            technician=TechnicianOnCard(
                id=assignment.technician_id, name=assignment.technician_name
            ),
        )
    if action.kind is ActionKind.CHANGE_COMPLAINT:
        return replace(view, changes=changes_on_card(uow, action.content))
    return view


def _complaint_of(action: ActionRecord) -> UUID:
    if action.complaint_id is None:
        raise RuntimeError("only a new problem has no complaint")
    return action.complaint_id


def _view_of(
    conversation: ConversationRecord,
    action: ActionRecord,
    complaint: ComplaintRecord | None,
    effect: ActionEffect | None,
    *,
    now: datetime,
    lines: Sequence[SavedLine],
    question: str | None = None,
    why_not: EndReason = EndReason.NOT_POSSIBLE,
    job: str | None = None,
) -> ActionView:
    state, end_reason = state_of(
        action.status,
        expires_at=action.expires_at,
        possible=effect is not None,
        now=now,
        why_not=why_not,
    )
    can_write = ConversationAction.SEND_MESSAGE in conversation.allowed_actions
    return ActionView(
        id=action.id,
        kind=action.kind,
        title=action_title(
            action.kind,
            None if complaint is None else complaint.reference,
            action.content,
            job=job,
        ),
        state=state,
        end_reason=end_reason,
        error_code=action.error_code,
        effect=effect,
        complaint_id=None if complaint is None else complaint.id,
        complaint_reference=None if complaint is None else complaint.reference,
        complaint_status=None if complaint is None else complaint.status,
        version=None if complaint is None else complaint.version,
        question=question,
        lines=lines,
        expires_at=action.expires_at,
        closed_at=action.closed_at,
        created_at=action.created_at,
        buttons=tuple(ActionButton) if state is ActionState.OPEN and can_write else (),
    )


def _read_new_problem(
    uow: UnitOfWork,
    actor: ActorContext,
    conversation: ConversationRecord,
    action: ActionRecord,
    *,
    now: datetime,
) -> ActionView | None:
    """None when the person may not see the complaint, or the equipment, any more."""
    waits = action.status is ActionStatus.OPEN and now < action.expires_at
    try:
        complaint = None if action.complaint_id is None else uow.lifecycle.get(action.complaint_id)
        report = read_report(uow, actor, action, is_open=waits)
    except NotFoundError:
        return None
    effect = action.result
    if waits and report.is_possible:
        effect = ActionEffect.CREATED
    return replace(
        _view_of(conversation, action, complaint, effect, now=now, lines=report.lines),
        similar=report.similar,
        asks_for_whom=report.asks_for_whom,
    )


class ListPreparedActions:
    """The newest of one conversation, the oldest of them first. For the assistant, so that it
    knows what the person did with its cards."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_READ_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, conversation_id: UUID) -> Sequence[ActionView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(conversation_id)
            ids = [one.id for one in uow.prepared_actions.latest(conversation.id, limit=NEWEST)]
            views = read_actions(uow, actor, conversation, ids)
        return [views[one] for one in reversed(ids) if one in views]


# --- Preparing ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class Place:
    """Which answer prepares something. Never chosen by a model."""

    conversation_id: UUID
    run_id: UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class Prepared:
    kind: ActionKind
    effect: ActionEffect
    # The same was waiting already, so there is no second card.
    was_there: bool
    # Of a new problem: there are similar complaints, and the button says that it is another one.
    asks_if_different: bool = False
    asks_for_whom: bool = False


def check_place(conversation: ConversationRecord, complaint_id: UUID | None) -> None:
    """A chat about one complaint changes only this one. So nothing is mixed up, and two clicks
    at the same time never wait for each other. ``None``: a new problem."""
    if complaint_id is None and conversation.complaint_id is not None:
        raise InvalidInputError(
            f"This chat is about {conversation.complaint_reference} already, and a chat has one"
            " complaint. For another problem, the customer starts a new chat or uses the form."
        )
    if conversation.complaint_id not in (None, complaint_id):
        raise InvalidInputError(
            f"In this chat only complaint {conversation.complaint_reference} can be changed. For"
            " another one, the customer uses its own page or chat."
        )


class _Prepare:
    """Changes nothing about the complaint."""

    required_permission: ClassVar[Permission]
    _kind: ClassVar[ActionKind]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _content(
        self, uow: UnitOfWork, complaint: ComplaintRecord, wanted: Mapping[str, object]
    ) -> tuple[Mapping[str, object], InformationRequestRecord | None]:
        return {"reason": clean_comment(str(wanted["reason"]), required=True)}, None

    def _prepare(
        self,
        actor: ActorContext,
        place: Place,
        complaint_id: UUID,
        wanted: Mapping[str, object],
    ) -> Prepared:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(place.conversation_id)
            check_place(conversation, complaint_id)
            # Locked, although nothing changes: the new rows point to it, and somebody who
            # changes it may be waiting for this conversation.
            complaint = uow.lifecycle.get(complaint_id, lock=True)
            content, question = self._content(uow, complaint, wanted)
            new = NewAction(
                conversation_id=conversation.id,
                run_id=place.run_id,
                kind=self._kind,
                complaint_id=complaint.id,
                information_request_id=None if question is None else question.id,
                content=content,
                expires_at=datetime.now(UTC) + OPEN_FOR,
            )
            effect = _effect(uow, actor, new, complaint, question)
            return put_card(uow, place, new, effect, reference=complaint.reference)


def put_card(
    uow: UnitOfWork,
    place: Place,
    new: NewAction,
    effect: ActionEffect,
    *,
    reference: str | None,
    job: str | None = None,
    asks_if_different: bool = False,
    asks_for_whom: bool = False,
) -> Prepared:
    """Takes the place of an open one, and commits. What it points to is locked already."""
    conversation_id = new.conversation_id
    prepared = Prepared(
        kind=new.kind,
        effect=effect,
        was_there=False,
        asks_if_different=asks_if_different,
        asks_for_whom=asks_for_whom,
    )
    uow.conversations.lock(conversation_id)
    # A click may have created a complaint in this chat a moment ago.
    check_place(uow.conversations.get(conversation_id), new.complaint_id)
    waiting = uow.prepared_actions.open_in(conversation_id)
    if waiting is not None:
        if _is_same(waiting, new):
            return replace(prepared, was_there=True)
        uow.prepared_actions.close(waiting.id, ActionStatus.REPLACED)
    action = uow.prepared_actions.add(new)
    message_id = uuid4()
    uow.conversations.add_message(
        conversation_id,
        NewMessage(
            id=message_id,
            type=MessageType.CARD,
            content=action_title(new.kind, reference, new.content, job=job),
            card=CardLink(type=CardType.CONFIRMATION, prepared_action_id=action.id),
        ),
    )
    if not uow.runs.append(
        place.run_id,
        RunEventType.CARD_POSTED,
        {"message_id": str(message_id), "card_type": CardType.CONFIRMATION.value},
    ):
        # The person has stopped it, so they get no card. Nothing is saved.
        raise ConflictError("This answer was stopped.")
    uow.commit()
    return prepared


def _is_same(waiting: ActionRecord, new: NewAction) -> bool:
    return (
        waiting.kind is new.kind
        and waiting.complaint_id == new.complaint_id
        and waiting.information_request_id == new.information_request_id
        and waiting.asset_id == new.asset_id
        and waiting.follow_up_of_complaint_id == new.follow_up_of_complaint_id
        and waiting.approval_request_id == new.approval_request_id
        and waiting.technician_id == new.technician_id
        and waiting.assignment_id == new.assignment_id
        and waiting.work_order_id == new.work_order_id
        and waiting.content == new.content
        and datetime.now(UTC) < waiting.expires_at
    )


class PrepareCancellation(_Prepare):
    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CANCEL_OWN
    _kind = ActionKind.CANCEL_COMPLAINT

    def execute(
        self, actor: ActorContext, place: Place, complaint_id: UUID, *, reason: str
    ) -> Prepared:
        return self._prepare(actor, place, complaint_id, {"reason": reason})


class PrepareReopening(_Prepare):
    required_permission: ClassVar[Permission] = Permission.COMPLAINT_RESOLVE_OWN
    _kind = ActionKind.REOPEN_COMPLAINT

    def execute(
        self, actor: ActorContext, place: Place, complaint_id: UUID, *, reason: str
    ) -> Prepared:
        return self._prepare(actor, place, complaint_id, {"reason": reason})


class PrepareAnswer(_Prepare):
    """To the question that waits for the customer. A complaint never has two of them, so nobody
    has to say which one."""

    required_permission: ClassVar[Permission] = Permission.INFORMATION_REQUEST_RESPOND
    _kind = ActionKind.ANSWER_QUESTION

    def execute(
        self,
        actor: ActorContext,
        place: Place,
        complaint_id: UUID,
        *,
        text: str | None,
        fixed: bool | None,
    ) -> Prepared:
        return self._prepare(actor, place, complaint_id, {"text": text, "fixed": fixed})

    def _content(
        self, uow: UnitOfWork, complaint: ComplaintRecord, wanted: Mapping[str, object]
    ) -> tuple[Mapping[str, object], InformationRequestRecord | None]:
        found = uow.information_requests.page(
            status=InformationRequestStatus.OPEN,
            complaint_id=complaint.id,
            addressee=Role.CUSTOMER,
            limit=2,
        )
        if not found:
            raise InformationRequestNotOpenError("No question waits for the customer here.")
        if len(found) > 1:
            raise RuntimeError("a customer never has two open questions about one complaint")
        question = found[0]
        answers = chat_answers(
            question.kind,
            cast("str | None", wanted["text"]),
            fixed=cast("bool | None", wanted["fixed"]),
        )
        return {"answers": check_answers(question.fields, answers)}, question


# --- The buttons --------------------------------------------------------------------------

# It did not work, and trying again would not help. Everything else leaves the card open.
_FINAL = (
    InvalidTransitionError,
    PermissionDeniedError,
    InvalidInputError,
    TechnicianNotEligibleError,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Click:
    """What the person has seen and chosen. What will be saved is on the card already."""

    # Of what the card changes, as the card shows it. A new problem has none.
    expected_version: int | None = None
    # Only for a new problem: the similar complaints on the card. The click says that it is
    # another problem than these, and not than one that the person has not seen.
    seen_similar: frozenset[UUID] = frozenset()
    # Only for a new problem, when the card asks for it.
    customer_account_id: UUID | None = None


def _check_click(uow: UnitOfWork, actor: ActorContext, action: ActionRecord, click: Click) -> None:
    """A click that does not fit its card is a mistake of the app, and not the end of the card."""
    is_new = action.kind is ActionKind.CREATE_COMPLAINT
    if is_new == (click.expected_version is not None):
        raise InvalidInputError(
            "A new problem has no version." if is_new else "Send the version that the card shows.",
            details={"field": "expected_version"},
        )
    if not is_new and click.seen_similar:
        raise InvalidInputError(
            "Only a new problem has similar complaints.",
            details={"field": "seen_similar_complaint_ids"},
        )
    asks = is_new and action.status is ActionStatus.OPEN and account_of(uow, actor, action) is None
    if action.status is ActionStatus.OPEN and asks != (click.customer_account_id is not None):
        raise InvalidInputError(
            "Choose who this is for." if asks else "The account is known already.",
            details={"field": "customer_account_id"},
        )
    if (
        action.kind is ActionKind.ADD_FILES
        and action.status is ActionStatus.OPEN
        and not added_files(uow, actor, action)
    ):
        # The button opens the dialog, and the app comes back when something was saved.
        raise InvalidInputError("Add a photo or a file first.")


def _lock_subject(uow: UnitOfWork, actor: ActorContext, action: ActionRecord, click: Click) -> None:
    """What the click changes is always locked before the conversation: the complaint, or the
    account and the equipment of a new problem."""
    if action.complaint_id is not None:
        uow.lifecycle.get(action.complaint_id, lock=True)
    elif action.status is ActionStatus.OPEN:
        account_id = account_of(uow, actor, action) or click.customer_account_id
        lock_for_report(uow, actor, new_complaint(action, account_id))


def _perform(
    uow: UnitOfWork, actor: ActorContext, action: ActionRecord, click: Click
) -> tuple[ActionEffect, UUID]:
    """What it did, and to which complaint."""
    if action.kind is ActionKind.CREATE_COMPLAINT:
        created = create_from(
            uow,
            actor,
            action,
            chosen_account_id=click.customer_account_id,
            seen_similar=click.seen_similar,
        )
        return ActionEffect.CREATED, created.id
    if click.expected_version is None:
        raise RuntimeError("only a new problem has no version")
    complaint_id = _complaint_of(action)
    return _change(uow, actor, action, complaint_id, click.expected_version), complaint_id


def _change(
    uow: UnitOfWork,
    actor: ActorContext,
    action: ActionRecord,
    complaint_id: UUID,
    expected_version: int,
) -> ActionEffect:
    """The same code as behind the forms. It checks the rights and the status again."""
    if action.kind is ActionKind.DECIDE_REVIEW:
        return decide_from_card(uow, actor, action, expected_version)
    if action.kind is ActionKind.RELEASE_ASSIGNMENT:
        complaint = uow.lifecycle.get(complaint_id, lock=True)
        return release_from_card(uow, actor, action, complaint, expected_version)
    if action.kind is ActionKind.CHANGE_COMPLAINT:
        complaint = uow.lifecycle.get(complaint_id, lock=True)
        return change_from_card(uow, actor, action, complaint, expected_version)
    if action.work_order_id is not None:
        return change_job(uow, actor, action, expected_version)
    if action.kind is ActionKind.CANCEL_COMPLAINT:
        cancelled = cancel_as_customer(
            uow,
            actor,
            complaint_id,
            reason=str(action.content["reason"]),
            expected_version=expected_version,
        )
        return (
            ActionEffect.CANCELLED
            if cancelled.result is CancelOutcome.CANCELLED
            else ActionEffect.CANCELLATION_REQUESTED
        )
    if action.kind is ActionKind.REOPEN_COMPLAINT:
        reopen_as_customer(
            uow,
            actor,
            complaint_id,
            reason=str(action.content["reason"]),
            expected_version=expected_version,
            submitted_via=SubmittedVia.CHAT_TOOL,
        )
        return ActionEffect.REOPENED
    if action.information_request_id is None:
        raise RuntimeError("an answer always belongs to a question")
    check_version(uow.lifecycle.get(complaint_id, lock=True), expected_version)
    question, _ = submit_answer(
        uow,
        actor,
        action.information_request_id,
        _answers(action.content),
        submitted_via=SubmittedVia.CHAT_TOOL,
    )
    return _effect_of_answer(question, action.content)


class _Button:
    _operation: ClassVar[str]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def _in_role(self, actor: ActorContext, conversation_id: UUID) -> ActorContext:
        """With the rights of the conversation only, also when the person has more roles."""
        with self._open_unit_of_work(actor) as uow:
            return actor.in_role(uow.conversations.get(conversation_id).role)

    @staticmethod
    def _lock(uow: UnitOfWork, conversation_id: UUID, action_id: UUID) -> ActionRecord:
        """Two tabs: the second one waits here, and then sees what the first has done."""
        conversation = uow.conversations.get(conversation_id)
        if ConversationAction.SEND_MESSAGE not in conversation.allowed_actions:
            raise ConversationReadOnlyError()
        uow.conversations.lock(conversation_id)
        return uow.prepared_actions.get(conversation_id, action_id)

    def _finish(
        self, uow: UnitOfWork, actor: ActorContext, key: str, conversation_id: UUID, id_: UUID
    ) -> ActionView:
        uow.idempotency.complete(operation=self._operation, key=key, resource_id=id_, result={})
        view = self._view(uow, actor, conversation_id, id_)
        uow.commit()
        return view

    @staticmethod
    def _view(
        uow: UnitOfWork, actor: ActorContext, conversation_id: UUID, action_id: UUID
    ) -> ActionView:
        conversation = uow.conversations.get(conversation_id)
        views = read_actions(uow, actor, conversation, [action_id])
        if action_id not in views:
            raise NotFoundError()
        return views[action_id]


def _refuse_closed(action: ActionRecord) -> None:
    if action.status is not ActionStatus.OPEN or datetime.now(UTC) >= action.expires_at:
        raise PreparedActionNotOpenError(details={"current_status": action.status})


class ConfirmPreparedAction(_Button):
    """The customer has pressed the button. No model takes part.

    A second click shows what the first one did. When the complaint has changed since the person
    saw the card, nothing happens, and the app shows the new state (``StaleVersionError``). The
    same when somebody has reported a similar problem since (``PossibleDuplicateError``).
    """

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE
    _operation = "conversation.confirm_action"

    def execute(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        action_id: UUID,
        click: Click,
        *,
        idempotency_key: str,
    ) -> ActionView:
        actor.require(self.required_permission)
        actor = self._in_role(actor, conversation_id)
        request: dict[str, object] = {
            "conversation_id": conversation_id,
            "action_id": action_id,
            "expected_version": click.expected_version,
        }
        if click.expected_version is None:
            request |= {
                "seen_similar": sorted(map(str, click.seen_similar)),
                "customer_account_id": click.customer_account_id,
            }
        with self._open_unit_of_work(actor) as uow:
            uow.conversations.get(conversation_id)
            _check_click(uow, actor, uow.prepared_actions.get(conversation_id, action_id), click)
        try:
            with self._open_unit_of_work(actor) as uow:
                stored = uow.idempotency.begin(
                    operation=self._operation, key=idempotency_key, request=request
                )
                if stored is not None:
                    return self._view(uow, actor, conversation_id, action_id)
                uow.conversations.get(conversation_id)
                action = uow.prepared_actions.get(conversation_id, action_id)
                _lock_subject(uow, actor, action, click)
                action = self._lock(uow, conversation_id, action_id)
                if action.status is not ActionStatus.DONE:
                    _refuse_closed(action)
                    effect, complaint_id = _perform(uow, actor, action, click)
                    uow.prepared_actions.close(
                        action_id,
                        ActionStatus.DONE,
                        result=effect,
                        created_complaint_id=complaint_id
                        if effect is ActionEffect.CREATED
                        else None,
                    )
                    uow.audit.record(
                        action="prepared_action.confirmed",
                        resource_type="prepared_action",
                        resource_id=action_id,
                        changes={
                            "kind": action.kind,
                            "complaint_id": complaint_id,
                            "result": effect,
                        }
                        | (
                            {}
                            if action.work_order_id is None
                            else {"work_order_id": action.work_order_id}
                        ),
                    )
                return self._finish(uow, actor, idempotency_key, conversation_id, action_id)
        except _FINAL as error:
            # Nothing of it was saved. The card must say so.
            return self._failed(actor, conversation_id, action_id, request, idempotency_key, error)

    def _failed(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        action_id: UUID,
        request: Mapping[str, object],
        key: str,
        error: AppError,
    ) -> ActionView:
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(operation=self._operation, key=key, request=request)
            if stored is not None:
                return self._view(uow, actor, conversation_id, action_id)
            action = self._lock(uow, conversation_id, action_id)
            if action.status is ActionStatus.OPEN:
                uow.prepared_actions.close(
                    action_id,
                    ActionStatus.FAILED,
                    error_code=error.code,
                    # The card goes on showing the reasons, as the review screen does.
                    error_details=error.details
                    if isinstance(error, TechnicianNotEligibleError)
                    else None,
                )
            return self._finish(uow, actor, key, conversation_id, action_id)


class RefusePreparedAction(_Button):
    """The customer does not want it. Nothing about the complaint changes."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE
    _operation = "conversation.refuse_action"

    def execute(
        self, actor: ActorContext, conversation_id: UUID, action_id: UUID, *, idempotency_key: str
    ) -> ActionView:
        actor.require(self.required_permission)
        actor = self._in_role(actor, conversation_id)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"conversation_id": conversation_id, "action_id": action_id},
            )
            if stored is not None:
                return self._view(uow, actor, conversation_id, action_id)
            action = self._lock(uow, conversation_id, action_id)
            if action.status is not ActionStatus.REFUSED:
                _refuse_closed(action)
                uow.prepared_actions.close(action_id, ActionStatus.REFUSED)
            return self._finish(uow, actor, idempotency_key, conversation_id, action_id)
