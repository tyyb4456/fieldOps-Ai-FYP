"""What the assistant prepares and the customer confirms (ADR 0010, decision 4).

A tool only prepares: it saves what should happen, and posts a card. A click on the card runs the
same code as the page of the complaint, without a model. That change and the new state of the
card are one transaction, so a card never says something that has not happened.

Locks are taken in the order of all conversations: the complaint, the conversation, the run.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar, cast
from uuid import UUID, uuid4

from app.application.complaints.cancel import (
    CancelOutcome,
    cancel_as_customer,
    check_cancellation,
)
from app.application.complaints.closing import check_version
from app.application.complaints.ports import ComplaintRecord
from app.application.complaints.resolution import check_reopening, reopen_as_customer
from app.application.context import ActorContext
from app.application.conversations.action_ports import ActionRecord, NewAction
from app.application.conversations.ports import CardLink, ConversationRecord, NewMessage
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
)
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
class SavedLine:
    """One thing that will be saved, or was."""

    key: str
    label: str
    value: object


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
    complaint_id: UUID
    complaint_reference: str
    # Of the complaint now. It is sent with the click.
    version: int
    # Of an answer: what our team has asked.
    question: str | None
    lines: Sequence[SavedLine]
    expires_at: datetime
    closed_at: datetime | None
    created_at: datetime
    buttons: tuple[ActionButton, ...]


def _lines(action: ActionRecord, question: InformationRequestRecord | None) -> Sequence[SavedLine]:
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
        if action.complaint_id not in complaints:
            try:
                complaints[action.complaint_id] = uow.lifecycle.get(action.complaint_id)
            except NotFoundError:
                complaints[action.complaint_id] = None
        complaint = complaints[action.complaint_id]
        question = (
            None
            if action.information_request_id is None
            else questions.get(action.information_request_id)
        )
        if complaint is None or (action.kind is ActionKind.ANSWER_QUESTION and question is None):
            continue
        effect = action.result
        if action.status is ActionStatus.OPEN and now < action.expires_at:
            try:
                effect = _effect(uow, actor, action, complaint, question)
            except (ConflictError, PermissionDeniedError):
                effect = None
        state, end_reason = state_of(
            action.status, expires_at=action.expires_at, possible=effect is not None, now=now
        )
        can_write = ConversationAction.SEND_MESSAGE in conversation.allowed_actions
        views[action.id] = ActionView(
            id=action.id,
            kind=action.kind,
            title=action_title(action.kind, complaint.reference),
            state=state,
            end_reason=end_reason,
            error_code=action.error_code,
            effect=effect,
            complaint_id=complaint.id,
            complaint_reference=complaint.reference,
            version=complaint.version,
            question=None if question is None else question.prompt,
            lines=_lines(action, question),
            expires_at=action.expires_at,
            closed_at=action.closed_at,
            created_at=action.created_at,
            buttons=tuple(ActionButton) if state is ActionState.OPEN and can_write else (),
        )
    return views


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


def check_place(conversation: ConversationRecord, complaint_id: UUID) -> None:
    """A chat about one complaint changes only this one. So nothing is mixed up, and two clicks
    at the same time never wait for each other."""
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
            uow.conversations.lock(conversation.id)
            waiting = uow.prepared_actions.open_in(conversation.id)
            if waiting is not None:
                if _is_same(waiting, new):
                    return Prepared(kind=new.kind, effect=effect, was_there=True)
                uow.prepared_actions.close(waiting.id, ActionStatus.REPLACED)
            action = uow.prepared_actions.add(new)
            message_id = uuid4()
            uow.conversations.add_message(
                conversation.id,
                NewMessage(
                    id=message_id,
                    type=MessageType.CARD,
                    content=action_title(new.kind, complaint.reference),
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
            return Prepared(kind=new.kind, effect=effect, was_there=False)


def _is_same(waiting: ActionRecord, new: NewAction) -> bool:
    return (
        waiting.kind is new.kind
        and waiting.complaint_id == new.complaint_id
        and waiting.information_request_id == new.information_request_id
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
_FINAL = (InvalidTransitionError, PermissionDeniedError, InvalidInputError)


def _perform(
    uow: UnitOfWork, actor: ActorContext, action: ActionRecord, expected_version: int
) -> ActionEffect:
    """The same code as behind the forms. It checks the rights and the status again."""
    if action.kind is ActionKind.CANCEL_COMPLAINT:
        cancelled = cancel_as_customer(
            uow,
            actor,
            action.complaint_id,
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
            action.complaint_id,
            reason=str(action.content["reason"]),
            expected_version=expected_version,
            submitted_via=SubmittedVia.CHAT_TOOL,
        )
        return ActionEffect.REOPENED
    if action.information_request_id is None:
        raise RuntimeError("an answer always belongs to a question")
    check_version(uow.lifecycle.get(action.complaint_id, lock=True), expected_version)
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
    saw the card, nothing happens, and the app shows the new state (``StaleVersionError``).
    """

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE
    _operation = "conversation.confirm_action"

    def execute(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        action_id: UUID,
        *,
        expected_version: int,
        idempotency_key: str,
    ) -> ActionView:
        actor.require(self.required_permission)
        actor = self._in_role(actor, conversation_id)
        request = {
            "conversation_id": conversation_id,
            "action_id": action_id,
            "expected_version": expected_version,
        }
        try:
            with self._open_unit_of_work(actor) as uow:
                stored = uow.idempotency.begin(
                    operation=self._operation, key=idempotency_key, request=request
                )
                if stored is not None:
                    return self._view(uow, actor, conversation_id, action_id)
                # The complaint is always locked before the conversation.
                uow.conversations.get(conversation_id)
                action = uow.prepared_actions.get(conversation_id, action_id)
                uow.lifecycle.get(action.complaint_id, lock=True)
                action = self._lock(uow, conversation_id, action_id)
                if action.status is not ActionStatus.DONE:
                    _refuse_closed(action)
                    effect = _perform(uow, actor, action, expected_version)
                    uow.prepared_actions.close(action_id, ActionStatus.DONE, result=effect)
                    uow.audit.record(
                        action="prepared_action.confirmed",
                        resource_type="prepared_action",
                        resource_id=action_id,
                        changes={
                            "kind": action.kind,
                            "complaint_id": action.complaint_id,
                            "result": effect,
                        },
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
                uow.prepared_actions.close(action_id, ActionStatus.FAILED, error_code=error.code)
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
