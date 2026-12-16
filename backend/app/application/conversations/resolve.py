"""Opening a conversation: the one that exists, or a new one (Doc 09 §8.1)."""

from dataclasses import asdict, dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.cards import add_open_questions
from app.application.conversations.ports import ConversationRecord, NewConversation
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import ConflictError, InvalidInputError, PermissionDeniedError
from app.domain.conversations.enums import ConversationPurpose, ConversationScope
from app.domain.conversations.rules import SCOPES, check_purpose
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationRequest:
    scope: ConversationScope
    # In which of their roles the person is working. It only chooses among roles they have.
    area: Role | None = None
    purpose: ConversationPurpose | None = None
    complaint_id: UUID | None = None
    work_order_id: UUID | None = None
    asset_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ResolvedConversation:
    conversation: ConversationRecord
    created: bool


def _choose_role(actor: ActorContext, area: Role | None) -> Role:
    if area is not None:
        if area not in actor.roles:
            raise PermissionDeniedError()
        return area
    if len(actor.roles) != 1:
        raise InvalidInputError(
            "Say in which of your roles you want to talk.", details={"field": "area"}
        )
    return next(iter(actor.roles))


def _refused(field: str, message: str) -> InvalidInputError:
    return InvalidInputError(message, details={"field": field})


def _check_shape(request: ConversationRequest, role: Role) -> bool:
    """What fits together, before anything is read. True for a customer's new problem."""
    if request.scope is ConversationScope.KNOWLEDGE:
        raise _refused("scope", "Conversations about the manuals are not possible yet.")
    if request.scope not in SCOPES[role]:
        raise PermissionDeniedError()
    is_complaint = request.scope is ConversationScope.COMPLAINT
    is_job = request.scope is ConversationScope.WORK_ORDER
    if request.complaint_id is not None and not is_complaint:
        raise _refused("complaint_id", "Only a conversation about a complaint can have one.")
    if request.work_order_id is not None and not is_job:
        raise _refused("work_order_id", "Only a conversation about a job can have one.")
    if is_job and request.work_order_id is None:
        raise _refused("work_order_id", "Say which job this is about.")
    is_intake = is_complaint and role is Role.CUSTOMER and request.complaint_id is None
    if is_complaint and request.complaint_id is None and not is_intake:
        raise _refused("complaint_id", "Say which complaint this is about.")
    if request.asset_id is not None and not is_intake:
        raise _refused("asset_id", "Only a conversation about a new problem can have one.")
    return is_intake


def _describe(
    uow: UnitOfWork, actor: ActorContext, request: ConversationRequest, role: Role, is_intake: bool
) -> NewConversation:
    """Reads what it is about, so nobody opens one about something they may not see."""
    account_id = complaint_id = None
    if request.complaint_id is not None:
        complaint = uow.lifecycle.get(request.complaint_id)
        complaint_id = complaint.id
        account_id = complaint.customer_account_id
    elif request.work_order_id is not None:
        complaint_id = uow.work.get(request.work_order_id).complaint_id
    elif request.asset_id is not None:
        asset = uow.lifecycle.find_asset(request.asset_id)
        if asset is None or asset.customer_account_id not in actor.account_ids or not asset.active:
            # The same answer for all three, so it tells nothing about the equipment of others.
            raise _refused("asset_id", "Choose equipment from your list.")
        account_id = asset.customer_account_id
    elif is_intake and len(actor.account_ids) == 1:
        account_id = next(iter(actor.account_ids))
    return NewConversation(
        scope=request.scope,
        purpose=check_purpose(role, request.scope, request.purpose, is_intake=is_intake),
        role=role,
        customer_account_id=account_id if role is Role.CUSTOMER else None,
        complaint_id=complaint_id,
        work_order_id=request.work_order_id,
        asset_id=request.asset_id,
    )


class ResolveConversation:
    """About a complaint or a job, a person has one active conversation for each role, and this
    finds it again. A general one, and one about a new problem, is always new."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE
    _operation = "conversation.resolve"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, request: ConversationRequest, *, idempotency_key: str
    ) -> ResolvedConversation:
        actor.require(self.required_permission)
        role = _choose_role(actor, request.area)
        is_intake = _check_shape(request, role)
        # With this one role only. Otherwise an admin who is also a customer would reach the
        # complaints of other customers in a customer's conversation.
        acting = actor.in_role(role)
        with self._open_unit_of_work(acting) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={**asdict(request), "area": role},
            )
            if stored is not None and stored.resource_id is not None:
                return ResolvedConversation(
                    uow.conversations.get(stored.resource_id), bool(stored.result["created"])
                )
            new = _describe(uow, acting, request, role, is_intake)
            conversation_id = self._find(uow, request, role)
            created = False
            if conversation_id is None:
                if new.complaint_id is not None:
                    # Who asks something or changes the status has this lock too. So a card is
                    # posted into this conversation, or its question is found below.
                    uow.lifecycle.get(new.complaint_id, lock=True)
                conversation_id = uow.conversations.add(new)
                created = conversation_id is not None
            if conversation_id is None:  # Another tab was faster.
                conversation_id = self._find(uow, request, role)
            if conversation_id is None:
                raise ConflictError("Another change happened at the same time. Try again.")
            if created:
                add_open_questions(
                    uow,
                    conversation_id,
                    role,
                    complaint_id=new.complaint_id,
                    work_order_id=new.work_order_id,
                )
            uow.idempotency.complete(
                operation=self._operation,
                key=idempotency_key,
                resource_id=conversation_id,
                result={"created": created},
            )
            conversation = uow.conversations.get(conversation_id)
            uow.commit()
            return ResolvedConversation(conversation, created)

    @staticmethod
    def _find(uow: UnitOfWork, request: ConversationRequest, role: Role) -> UUID | None:
        if request.complaint_id is None and request.work_order_id is None:
            return None
        return uow.conversations.find_active(
            role, complaint_id=request.complaint_id, work_order_id=request.work_order_id
        )
