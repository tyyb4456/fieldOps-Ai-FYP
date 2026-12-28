"""What the Customer Agent can do for a customer (ADR 0010, decision 4).

Four of these tools change nothing: they only put a card into the chat, and the customer decides
with its buttons. A note is saved at once, but only with the customer's own words.
"""

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, Field

from app.ai.context import AnswerContext
from app.ai.tools.base import AgentTool, Arguments
from app.ai.tools.customer import (
    AboutComplaint,
    complaint_of,
    find_complaint,
    similar_ones,
    written_references,
)
from app.ai.tools.customer_words import CONFIRM, CONFIRM_DIFFERENT, SEVERITY, WILL
from app.application.conversations.actions import (
    Place,
    PrepareAnswer,
    PrepareCancellation,
    Prepared,
    PrepareReopening,
)
from app.application.conversations.prepare_report import (
    PrepareReport,
    SimilarFirst,
    WantedReport,
)
from app.application.conversations.quoted_notes import SaveQuotedNote
from app.application.permissions import Permission
from app.domain.complaints.enums import Severity

_Reason = Annotated[str, Field(min_length=1, max_length=2000)]
_Text = Annotated[str, Field(min_length=1, max_length=4000)]
_COPIED = (
    "Copied exactly from a message that the customer wrote in this chat, without a change and"
    " without a translation. Anything else is refused."
)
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
    text: _Text = Field(description=_COPIED)


_TOO = " If they said it, copied in the same way."


def _as_text(value: object) -> object:
    """The tool asks for text, and not for a list: free models send text anyway, and then their
    provider refuses the call before it gets here. A list is understood too."""
    if isinstance(value, list) and all(isinstance(one, str) for one in value):
        return "\n".join(value)
    return value


def _or_nothing(value: object) -> object:
    """Models write an empty text for something that they leave out."""
    text = _as_text(value)
    return None if isinstance(text, str) and not text.strip() else text


# Something that can be left out.
_Fact = Annotated[
    Annotated[str, Field(max_length=500)] | None,
    BeforeValidator(_or_nothing),
]


def _as_severity(value: object) -> object:
    """The model reads these in words, so it also answers with them."""
    if isinstance(value, str):
        said = value.strip().lower().replace("_", " ")
        return {words: severity for severity, words in SEVERITY.items()}.get(said, value)
    return value


class ReportIt(Arguments):
    description: Annotated[_Text, BeforeValidator(_as_text)] = Field(
        description="What is wrong. Several parts: each on its own line. " + _COPIED
    )
    asset_id: UUID | None = Field(
        default=None, description="The equipment: its asset_id from get_customer_assets."
    )
    not_in_the_list: bool = Field(
        default=False,
        description="True only if it is not in get_customer_assets.",
    )
    since_when: _Fact = Field(default=None, description="Since when." + _TOO)
    where: _Fact = Field(default=None, description="The place." + _TOO)
    error_code: _Fact = Field(default=None, description="What the equipment shows." + _TOO)
    how_bad: Annotated[Severity | None, BeforeValidator(_as_severity)] = Field(
        default=None,
        description="Only if their words are clear. safety_risk: somebody could get hurt."
        " partly_working: it runs, but not as it should. minor: it can wait.",
    )
    follow_up_of: _Fact = Field(
        default=None,
        description="The reference of a completed complaint that this goes on with. Only if it has"
        ' the button "Report it again".',
    )
    different_from: _Fact = Field(
        default=None,
        description="The references of similar complaints, only after the customer has said that"
        " this is another problem than those.",
    )


def _place(context: AnswerContext) -> Place:
    question = context.question
    return Place(conversation_id=question.conversation.id, run_id=question.run_id)


def _waits(prepared: Prepared) -> dict[str, object]:
    button = CONFIRM_DIFFERENT if prepared.asks_if_different else CONFIRM[prepared.effect]
    told: dict[str, object] = {
        "done": False,
        "result": "The same card waits in this chat already."
        if prepared.was_there
        else "A card is in this chat now.",
        "button_that_the_customer_must_press": button,
        "what_happens_only_then": WILL[prepared.effect],
    }
    if prepared.asks_for_whom:
        told["also_on_the_card"] = "The customer chooses for which account it is."
    return told


def _ask_first(found: SimilarFirst) -> dict[str, object]:
    return {
        "done": False,
        "result": "No card was made, because there are similar complaints. Has the customer said"
        " in this chat already that it is another problem than these? Then do not ask again: use"
        " create_complaint again now, with their references in different_from. If not, tell the"
        " customer about them and ask: is it the same problem, so that you add their details or"
        " open it again, or is it another problem? Wait for their answer.",
        "similar_complaints": similar_ones(found.similar),
    }


def _parts(text: str) -> list[str]:
    """Each line is looked for on its own. Lines without any word say nothing."""
    return [line for line in text.splitlines() if any(sign.isalnum() for sign in line)]


def _report(context: AnswerContext, wanted: ReportIt) -> dict[str, object]:
    details = {
        "since_when": wanted.since_when,
        "where": wanted.where,
        "error_code": wanted.error_code,
    }
    question = context.question
    prepared = PrepareReport(context.open_unit_of_work).execute(
        question.actor,
        _place(context),
        question.message_id,
        WantedReport(
            description=_parts(wanted.description),
            asset_id=wanted.asset_id,
            is_not_listed=wanted.not_in_the_list,
            details={name: said for name, said in details.items() if said is not None},
            severity=wanted.how_bad,
            follow_up_of_complaint_id=None
            if wanted.follow_up_of is None
            else find_complaint(context, wanted.follow_up_of),
            different_from=written_references(wanted.different_from or ""),
        ),
    )
    return _ask_first(prepared) if isinstance(prepared, SimilarFirst) else _waits(prepared)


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

CREATE_COMPLAINT = AgentTool(
    name="create_complaint",
    description="Prepares the report of a new problem, or returns similar complaints instead."
    + _NOT_YET,
    arguments=ReportIt,
    run=_report,
    private=frozenset({"description", "since_when", "where", "error_code"}),
    permissions=frozenset({Permission.COMPLAINT_CREATE}),
)
CANCEL_COMPLAINT = AgentTool(
    name="cancel_complaint",
    description="Prepares to cancel a complaint, or to ask our team to cancel it when work has"
    " started. Only when the customer clearly wants that." + _NOT_YET,
    arguments=CancelIt,
    run=_cancel,
    private=frozenset({"reason"}),
    permissions=frozenset({Permission.COMPLAINT_CANCEL_OWN}),
)
REOPEN_COMPLAINT = AgentTool(
    name="reopen_complaint",
    description="Prepares to open a completed complaint again, because the same problem is back."
    + _NOT_YET,
    arguments=ReopenIt,
    run=_reopen,
    private=frozenset({"reason"}),
    permissions=frozenset({Permission.COMPLAINT_RESOLVE_OWN}),
)
SUBMIT_REQUESTED_INFORMATION = AgentTool(
    name="submit_requested_information",
    description="Prepares the customer's answer to the question of our team that waits on a"
    ' complaint, also to "Is it fixed?".' + _NOT_YET,
    arguments=AnswerIt,
    run=_answer,
    private=frozenset({"answer"}),
    permissions=frozenset({Permission.INFORMATION_REQUEST_RESPOND}),
)
ADD_COMPLAINT_NOTE = AgentTool(
    name="add_complaint_note",
    description="Saves more details from the customer to an open complaint, at once. Only when the"
    " customer asks for it, or agreed to it. Not for an answer to a question of our team.",
    arguments=NoteIt,
    run=_note,
    private=frozenset({"text"}),
    permissions=frozenset({Permission.COMPLAINT_UPDATE_OWN}),
)
