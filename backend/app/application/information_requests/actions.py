"""What the reader of a question may do with it."""

from dataclasses import replace

from app.application.context import ActorContext
from app.application.information_requests.ports import InformationRequestRecord
from app.application.permissions import Permission
from app.domain.information_requests.rules import question_actions
from app.domain.organizations.enums import Role


def is_addressee(actor: ActorContext, request: InformationRequestRecord) -> bool:
    """Any member of the customer account answers for it. A technician answers alone."""
    if request.addressee_role is Role.CUSTOMER:
        return request.customer_account_id in actor.account_ids
    return request.addressee_user_id == actor.user_id


def for_reader(actor: ActorContext, request: InformationRequestRecord) -> InformationRequestRecord:
    return replace(
        request,
        allowed_actions=question_actions(
            request.kind,
            request.status,
            is_addressee=Permission.INFORMATION_REQUEST_RESPOND in actor.permissions
            and is_addressee(actor, request),
            is_admin=Permission.INFORMATION_REQUEST_CREATE in actor.permissions,
        ),
    )
