"""What the Customer Agent can do for a customer (ADR 0010, decision 4).

Three of these tools change nothing: they only put a card into the chat, and the customer decides
with its buttons. A note is saved at once, but only with the customer's own words.
"""

from typing import Annotated

from pydantic import BeforeValidator, Field

from app.ai.context import AnswerContext
from app.ai.tools.base import AgentTool
from app.ai.tools.customer import AboutComplaint, complaint_of
from app.ai.tools.customer_words import CONFIRM, WILL
from app.application.conversations.actions import (
    Place,
    PrepareAnswer,
    PrepareCancellation,
    Prepared,
    PrepareReopening,
)
from app.application.conversations.quoted_notes import SaveQuotedNote

_Reason = Annotated[str, Field(min_length=1, max_length=2000)]
_Text = Annotated[str, Field(min_length=1, max_length=4000)]
_THEIR_WORDS = (
    " In the words, the language and the letters of the customer. If they gave none, ask."
)


def _in_words(value: object) -> object:
    """The question shows the model these two choices, so it also answers with them."""
    if isinstance(value, str):
        said = value.strip().lower().replace("_", " ")
        return {"fixed": True, "not fixed": False}.get(said, value)
    return value


class CancelIt(AboutComplaint):
    reason: _Reason = Field(
        description="Why the customer does not need it any more." + _THEIR_WORDS
    )


class ReopenIt(AboutComplaint):
    reason: _Reason = Field(description="What is wrong now." + _THEIR_WORDS)


class AnswerIt(AboutComplaint):
    answer: _Text | None = Field(
        default=None,
        description="What the customer answers, or what is still wrong." + _THEIR_WORDS,
    )
    fixed: Annotated[bool | None, BeforeValidator(_in_words)] = Field(
        default=None,
        description='Only for the question "Is it fixed?": true if the customer clearly said that'
        " it is fixed, false if it is still a problem. Then say in answer what is still wrong.",
    )


class NoteIt(AboutComplaint):
    text: _Text = Field(
        description="Copied exactly from a message that the customer wrote in this chat, without"
        " a change and without a translation. Anything else is refused."
    )


def _place(context: AnswerContext) -> Place:
    question = context.question
    return Place(conversation_id=question.conversation.id, run_id=question.run_id)


def _waits(prepared: Prepared) -> dict[str, object]:
    return {
        "done": False,
        "result": "The same card waits in this chat already."
        if prepared.was_there
        else "A card is in this chat now.",
        "button_that_the_customer_must_press": CONFIRM[prepared.effect],
        "what_happens_only_then": WILL[prepared.effect],
    }


def _cancel(context: AnswerContext, wanted: CancelIt) -> dict[str, object]:
    return _waits(
        PrepareCancellation(context.open_unit_of_work).execute(
            context.question.actor,
            _place(context),
            complaint_of(context, wanted),
            reason=wanted.reason,
        )
    )


def _reopen(context: AnswerContext, wanted: ReopenIt) -> dict[str, object]:
    return _waits(
        PrepareReopening(context.open_unit_of_work).execute(
            context.question.actor,
            _place(context),
            complaint_of(context, wanted),
            reason=wanted.reason,
        )
    )


def _answer(context: AnswerContext, wanted: AnswerIt) -> dict[str, object]:
    return _waits(
        PrepareAnswer(context.open_unit_of_work).execute(
            context.question.actor,
            _place(context),
            complaint_of(context, wanted),
            text=wanted.answer,
            fixed=wanted.fixed,
        )
    )


def _note(context: AnswerContext, wanted: NoteIt) -> dict[str, object]:
    question = context.question
    note = SaveQuotedNote(context.open_unit_of_work).execute(
        question.actor,
        question.conversation.id,
        question.message_id,
        complaint_of(context, wanted),
        wanted.text,
    )
    if note.was_there:
        return {"done": True, "result": "This message was saved before. There is no second note."}
    return {"done": True, "saved": note.text, "result": "Our team can read it now."}


_NOT_YET = (
    " It only puts a card into this chat. Nothing happens until the customer presses its button."
)

CANCEL_COMPLAINT = AgentTool(
    name="cancel_complaint",
    description="Prepares to cancel a complaint, or to ask our team to cancel it when work has"
    " started. Only when the customer clearly wants that." + _NOT_YET,
    arguments=CancelIt,
    run=_cancel,
    private=frozenset({"reason"}),
)
REOPEN_COMPLAINT = AgentTool(
    name="reopen_complaint",
    description="Prepares to open a completed complaint again, because the same problem is back."
    + _NOT_YET,
    arguments=ReopenIt,
    run=_reopen,
    private=frozenset({"reason"}),
)
SUBMIT_REQUESTED_INFORMATION = AgentTool(
    name="submit_requested_information",
    description="Prepares the customer's answer to the question of our team that waits on a"
    ' complaint, also to "Is it fixed?".' + _NOT_YET,
    arguments=AnswerIt,
    run=_answer,
    private=frozenset({"answer"}),
)
ADD_COMPLAINT_NOTE = AgentTool(
    name="add_complaint_note",
    description="Saves more details from the customer to an open complaint, at once. Only when the"
    " customer asks for it, or agreed to it. Not for an answer to a question of our team.",
    arguments=NoteIt,
    run=_note,
    private=frozenset({"text"}),
)
