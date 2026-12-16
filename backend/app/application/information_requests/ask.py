"""The only way to ask a person something: the question, and its card in their chat."""

from app.application.conversations.cards import post_question
from app.application.information_requests.ports import (
    InformationRequestRecord,
    NewInformationRequest,
)
from app.application.ports import UnitOfWork


def ask(uow: UnitOfWork, request: NewInformationRequest) -> InformationRequestRecord:
    """In the transaction of the caller, who has locked the complaint."""
    question = uow.information_requests.insert(request)
    post_question(uow, question)
    return question
