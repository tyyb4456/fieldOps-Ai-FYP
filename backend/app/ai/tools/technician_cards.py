"""What the Technician Agent prepares for a technician (Doc 09 §15, ADR 0013, Part C).

These tools send nothing: each puts a card into the chat, and only the technician's click sends
it. The texts are found in the technician's own messages by the use cases.
"""

from collections.abc import Callable, Sequence
from typing import Annotated, Any

from pydantic import BeforeValidator, Field

from app.ai.context import AnswerContext
from app.ai.text import shorten
from app.ai.tools.admin_words import BLOCKER_REASON
from app.ai.tools.base import AgentTool, Arguments
from app.ai.tools.customer import written_reference
from app.ai.tools.technician_words import CARD_BUTTON, CARD_WILL, OUTCOME, STILL_NEEDED
from app.application.conversations.actions import Place
from app.application.conversations.prepare_work import (
    PrepareBlocker,
    PrepareCompletion,
    PreparedWork,
    PrepareFiles,
    PrepareReportAnswer,
    StillMissing,
    WantedReport,
)
from app.application.conversations.reports import SavedLine
from app.application.permissions import Permission
from app.domain.work_orders.enums import BlockerReason, CompletionOutcome

_COPIED = (
    " Copied exactly from the technician's messages in this chat, without a change and without a"
    " translation. Anything else is refused."
)
_LINES = " Several: each on its own line."
_LINE_LENGTH = 500


def _as_text(value: object) -> object:
    """A tool asks for text and not for a list (ADR 0010). A list is understood too, and an empty
    text is something that was left out."""
    if isinstance(value, list) and all(isinstance(one, str) for one in value):
        value = "\n".join(value)
    return None if isinstance(value, str) and not value.strip() else value


_REASONS = {label.lower(): reason for reason, label in BLOCKER_REASON.items()}


def _as_reason(value: object) -> object:
    """The results name them with the words of the app, so the model also answers with these."""
    if isinstance(value, str):
        said = value.strip().lower()
        return _REASONS.get(said, said.replace(" ", "_"))
    return value


def _as_fixed(value: object) -> object:
    if isinstance(value, str):
        said = value.strip().lower().replace("_", " ")
        return {"fixed": True, "not fixed": False, "": None}.get(said, value)
    return value


_Text = Annotated[Annotated[str, Field(max_length=4000)] | None, BeforeValidator(_as_text)]
_Job = Annotated[
    Annotated[str, Field(min_length=1, max_length=50)] | None, BeforeValidator(_as_text)
]
_WHICH_JOB = (
    "The reference of the job, such as WO-12. Leave it out in a chat about a job. In a general"
    " chat, leave it out only if one job is under way."
)


class CannotGoOn(Arguments):
    reason: Annotated[BlockerReason, BeforeValidator(_as_reason)] = Field(
        description="What fits their words best. part_missing, tool_missing, no_access (to the"
        " place or the equipment), not_safe, help_needed (of somebody else), other."
    )
    text: Annotated[
        Annotated[str, Field(min_length=1, max_length=4000, pattern=r"\S")],
        BeforeValidator(_as_text),
    ] = Field(description="What is in the way, and what they need." + _LINES + _COPIED)
    job: _Job = Field(default=None, description=_WHICH_JOB)


class ToJob(Arguments):
    job: _Job = Field(default=None, description=_WHICH_JOB)


class ReportIt(Arguments):
    fixed: Annotated[bool | None, BeforeValidator(_as_fixed)] = Field(
        default=None,
        description="Only if the technician has said it in this chat: true if the problem is"
        " fixed, false if not. Never conclude it from what they did.",
    )
    fixed_words: _Text = Field(
        default=None,
        description="With fixed: the words with which the technician said it." + _COPIED,
    )
    why_not_fixed: _Text = Field(
        default=None, description="Only if it is not fixed: why." + _COPIED
    )
    work_done: _Text = Field(
        default=None,
        description="What they did, if it is not written down on the job yet." + _LINES + _COPIED,
    )
    seen: _Text = Field(
        default=None,
        description="What they saw or measured, if it is not written down yet." + _LINES + _COPIED,
    )
    parts: _Text = Field(
        default=None,
        description="Parts that they used, if they are not written down yet." + _LINES + _COPIED,
    )
    notes: _Text = Field(
        default=None, description="Anything else that they want in the report." + _COPIED
    )
    job: _Job = Field(default=None, description=_WHICH_JOB)


def _place(context: AnswerContext) -> Place:
    question = context.question
    return Place(conversation_id=question.conversation.id, run_id=question.run_id)


def _parts(text: str | None) -> list[str]:
    """Each line is looked for on its own. Lines without any word say nothing."""
    return [line for line in (text or "").splitlines() if any(sign.isalnum() for sign in line)]


def _reference(job: str | None) -> str | None:
    return None if job is None else written_reference(job)


def _shown(line: SavedLine) -> str:
    if line.key == "reason":
        return BLOCKER_REASON[BlockerReason(str(line.value))]
    if line.key == "outcome":
        return OUTCOME[CompletionOutcome(str(line.value))]
    return shorten(str(line.value), _LINE_LENGTH)


def _waits(found: PreparedWork) -> dict[str, object]:
    effect = found.prepared.effect
    told: dict[str, object] = {
        "done": False,
        "job": found.job,
        "result": "The same card waits in this chat already."
        if found.prepared.was_there
        else "A card is in this chat now.",
        "button_that_the_technician_must_press": CARD_BUTTON[effect],
        "what_happens_only_then": CARD_WILL[effect],
    }
    if found.lines:
        told["on_the_card"] = {line.label: _shown(line) for line in found.lines}
    return told


def _ask(missing: StillMissing) -> dict[str, object]:
    fields: Sequence[str] = [STILL_NEEDED.get(field, field) for field in missing.fields]
    return {
        "done": False,
        "job": missing.job,
        "result": "No card was made, because something is missing. Ask the technician for it, and"
        " use this tool again after they have answered. Never fill it in yourself.",
        "ask_the_technician": fields,
    }


def _wanted(wanted: ReportIt) -> WantedReport:
    return WantedReport(
        job=_reference(wanted.job),
        work_performed=_parts(wanted.work_done),
        observations=_parts(wanted.seen),
        parts_used=_parts(wanted.parts),
        technician_notes=_parts(wanted.notes),
        fixed=wanted.fixed,
        fixed_words=wanted.fixed_words,
        why_not_fixed=wanted.why_not_fixed,
    )


def _blocker(context: AnswerContext, wanted: CannotGoOn) -> dict[str, object]:
    question = context.question
    return _waits(
        PrepareBlocker(context.open_unit_of_work).execute(
            question.actor,
            _place(context),
            question.message_id,
            reason=wanted.reason,
            texts=_parts(wanted.text) or [wanted.text],
            job=_reference(wanted.job),
        )
    )


def _files(context: AnswerContext, wanted: ToJob) -> dict[str, object]:
    return _waits(
        PrepareFiles(context.open_unit_of_work).execute(
            context.question.actor, _place(context), job=_reference(wanted.job)
        )
    )


def _with(
    use_case: type[PrepareCompletion] | type[PrepareReportAnswer],
) -> Callable[[AnswerContext, ReportIt], dict[str, object]]:
    def run(context: AnswerContext, wanted: ReportIt) -> dict[str, object]:
        question = context.question
        found = use_case(context.open_unit_of_work).execute(
            question.actor, _place(context), question.message_id, _wanted(wanted)
        )
        return _ask(found) if isinstance(found, StillMissing) else _waits(found)

    return run


_NOT_YET = (
    " It only puts a card into this chat. Nothing is sent until the technician presses its button."
)
_WORDS = frozenset(
    {"fixed_words", "why_not_fixed", "work_done", "seen", "parts", "notes"},
)
_READ = frozenset({Permission.WORK_ORDER_READ_ASSIGNED})

REPORT_BLOCKER = AgentTool(
    name="report_blocker",
    description="Prepares to tell our team that the technician cannot go on with a job, and why."
    " Only when they say that they are stuck now." + _NOT_YET,
    arguments=CannotGoOn,
    run=_blocker,
    private=frozenset({"text"}),
    permissions=_READ | {Permission.WORK_ORDER_UPDATE_ASSIGNED},
)
ATTACH_EVIDENCE = AgentTool(
    name="attach_evidence",
    description="Prepares a card with which the technician adds photos and files to a job that is"
    " under way. They choose the files themselves: you never get them." + _NOT_YET,
    arguments=ToJob,
    run=_files,
    permissions=_READ | {Permission.EVIDENCE_UPLOAD_ASSIGNED},
)
SUBMIT_REQUESTED_INFORMATION = AgentTool(
    name="submit_requested_information",
    description="Prepares the technician's answer to the question of our team about their report."
    " Only while such a question waits. Give only what was asked." + _NOT_YET,
    arguments=ReportIt,
    run=_with(PrepareReportAnswer),
    private=_WORDS,
    permissions=_READ | {Permission.INFORMATION_REQUEST_RESPOND},
)
SUBMIT_COMPLETION_DETAILS = AgentTool(
    name="submit_completion_details",
    description="Prepares the report of a job, when the technician wants to send it. What was"
    " written down on the job is in it already. If something is missing, the result says what to"
    " ask for. Not while a question of our team about the report waits." + _NOT_YET,
    arguments=ReportIt,
    run=_with(PrepareCompletion),
    private=_WORDS,
    permissions=_READ | {Permission.WORK_ORDER_UPDATE_ASSIGNED},
)

CARD_TOOLS: tuple[AgentTool[Any], ...] = (
    REPORT_BLOCKER,
    ATTACH_EVIDENCE,
    SUBMIT_REQUESTED_INFORMATION,
    SUBMIT_COMPLETION_DETAILS,
)
