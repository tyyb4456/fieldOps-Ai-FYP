"""Who may do what with a question (Doc 03 §4.16)."""

from enum import StrEnum

from app.domain.information_requests.enums import InformationRequestKind, InformationRequestStatus


class QuestionAction(StrEnum):
    ANSWER = "answer"
    # For admins, who no longer need the answer.
    CANCEL_QUESTION = "cancel_question"


def can_be_cancelled(kind: InformationRequestKind) -> bool:
    """ "Is it fixed?" ends only with an answer or after its time."""
    return kind is not InformationRequestKind.RESOLUTION_CONFIRMATION


def question_actions(
    kind: InformationRequestKind,
    status: InformationRequestStatus,
    *,
    is_addressee: bool,
    is_admin: bool,
) -> list[QuestionAction]:
    """What the app may offer. The use cases check again."""
    if status is not InformationRequestStatus.OPEN:
        return []
    actions = []
    if is_addressee:
        actions.append(QuestionAction.ANSWER)
    if is_admin and can_be_cancelled(kind):
        actions.append(QuestionAction.CANCEL_QUESTION)
    return actions
