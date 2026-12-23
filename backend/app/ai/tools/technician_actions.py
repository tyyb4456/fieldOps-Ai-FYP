"""What the Technician Agent can write down for a technician (Doc 09 §15, ADR 0013).

Both tools save at once, and only the technician's own words. ``SaveQuotedWork`` finds them in the
chat, and checks the job.
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, Field

from app.ai.context import AnswerContext
from app.ai.tools.base import AgentTool, Arguments
from app.ai.tools.customer import written_reference
from app.ai.tools.technician import still_needed
from app.ai.tools.technician_words import UPDATE
from app.application.conversations.quoted_work import QuotedWork, SaveQuotedWork, WantedWork
from app.application.permissions import Permission
from app.application.work_orders.readiness import GetCompletionReadiness
from app.common.exceptions import AppError
from app.domain.work_orders.enums import WorkUpdateType

_COPIED = (
    " Copied exactly from a message that the technician wrote in this chat, without a change and"
    " without a translation. Anything else is refused."
)
_WRITE = frozenset({Permission.WORK_ORDER_READ_ASSIGNED, Permission.WORK_ORDER_UPDATE_ASSIGNED})


class Kind(StrEnum):
    OBSERVATION = "observation"
    MEASUREMENT = "measurement"
    WORK_PERFORMED = "work_performed"
    NOTE = "note"


# The results name them with the words of the app, so the model also answers with these.
_SAID = {UPDATE[WorkUpdateType(kind)].lower(): kind for kind in Kind}


def _as_kind(value: object) -> object:
    if isinstance(value, str):
        said = value.strip().lower()
        return _SAID.get(said, said.replace(" ", "_"))
    return value


def _or_nothing(value: object) -> object:
    """Models write an empty text for something that they leave out, and a number as a number."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    return None if isinstance(value, str) and not value.strip() else value


_Text = Annotated[str, Field(min_length=1, max_length=4000, pattern=r"\S")]
_Job = Annotated[
    Annotated[str, Field(min_length=1, max_length=50)] | None, BeforeValidator(_or_nothing)
]
_WHICH_JOB = (
    "The reference of the job, such as WO-12. Leave it out in a chat about a job. In a general"
    " chat, leave it out only if one job is under way."
)


class Observation(Arguments):
    kind: Annotated[Kind, BeforeValidator(_as_kind)] = Field(
        default=Kind.OBSERVATION,
        description="observation: something that they saw or heard. measurement: a number with a"
        " unit. work_performed: something that they did. note: anything else for our team.",
    )
    text: _Text = Field(
        description="One thing, with the words that say what it is." + _COPIED,
    )
    value: Annotated[Annotated[str, Field(max_length=40)] | None, BeforeValidator(_or_nothing)] = (
        Field(
            default=None,
            description="Only for a measurement: the number, as it is in the text.",
        )
    )
    unit: Annotated[Annotated[str, Field(max_length=20)] | None, BeforeValidator(_or_nothing)] = (
        Field(default=None, description="Only for a measurement: its unit, as it is in the text.")
    )
    job: _Job = Field(default=None, description=_WHICH_JOB)


class Parts(Arguments):
    text: _Text = Field(
        description="The part, with its size and number if they wrote them. Several parts: each on"
        " its own line." + _COPIED
    )
    job: _Job = Field(default=None, description=_WHICH_JOB)


def _entry(entry: QuotedWork) -> dict[str, object]:
    told: dict[str, object] = {"text": entry.text}
    if entry.value is not None:
        told["value"] = f"{entry.value:f} {entry.unit}"
    if entry.was_there:
        told["note"] = "This was saved before. There is no second entry."
    return told


def _needs(context: AnswerContext, work_order_id: UUID) -> dict[str, object]:
    try:
        readiness = GetCompletionReadiness(context.open_unit_of_work).execute(
            context.question.actor, work_order_id
        )
    except AppError:
        # The job was reported or taken away a moment ago. What was saved is still saved.
        return {}
    return {"the_report_still_needs": still_needed(readiness)}


def _save(
    context: AnswerContext,
    update_type: WorkUpdateType,
    texts: Sequence[str],
    job: str | None,
    *,
    value: str | None = None,
    unit: str | None = None,
) -> dict[str, object]:
    question = context.question
    saved = SaveQuotedWork(context.open_unit_of_work).execute(
        question.actor,
        question.conversation.id,
        question.message_id,
        WantedWork(
            texts=texts,
            update_type=update_type,
            value=value,
            unit=unit,
            job=None if job is None else written_reference(job),
        ),
    )
    return {
        "done": True,
        "job": saved.job,
        "saved_as": UPDATE[update_type],
        "saved": [_entry(entry) for entry in saved.entries],
        "result": "Our team can read it on the job. It cannot be changed later.",
        **_needs(context, saved.work_order_id),
    }


def _observe(context: AnswerContext, wanted: Observation) -> dict[str, object]:
    return _save(
        context,
        WorkUpdateType(wanted.kind),
        [wanted.text],
        wanted.job,
        value=wanted.value,
        unit=wanted.unit,
    )


def _parts(context: AnswerContext, wanted: Parts) -> dict[str, object]:
    # Lines without any word say nothing.
    lines = [line for line in wanted.text.splitlines() if any(sign.isalnum() for sign in line)]
    return _save(context, WorkUpdateType.PART_USED, lines, wanted.job)


RECORD_TECHNICIAN_OBSERVATION = AgentTool(
    name="record_technician_observation",
    description="Saves at once, on a job that is under way, one thing that the technician saw,"
    " measured or did, in their own words. Only what they have told you. Not for parts.",
    arguments=Observation,
    run=_observe,
    private=frozenset({"text", "value", "unit"}),
    permissions=_WRITE,
)
RECORD_PARTS_USED = AgentTool(
    name="record_parts_used",
    description="Saves at once, on a job that is under way, the parts that the technician has used,"
    " in their own words. Not for parts that are missing or that they will need.",
    arguments=Parts,
    run=_parts,
    private=frozenset({"text"}),
    permissions=_WRITE,
)
