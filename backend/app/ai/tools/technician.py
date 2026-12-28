"""What the Technician Agent can look up (Doc 09 §15, ADR 0013).

Everything comes from the same use cases as the technician's screens, which find only their own
jobs. Left out: names of people and of customer accounts, contact details, and the address of the
site. The page of the job shows what the technician needs of them.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BeforeValidator, Field

from app.ai.context import AnswerContext
from app.ai.investigation.search import search_content
from app.ai.text import shorten
from app.ai.tools.admin_words import BLOCKER_REASON
from app.ai.tools.base import AgentTool, Arguments
from app.ai.tools.customer import written_reference
from app.ai.tools.technician_words import (
    CARD,
    CARD_DID,
    CARD_ENDED,
    NEXT_STEP,
    NOTHING_NEEDED,
    OUTCOME,
    QUESTION,
    SEVERITY,
    STATUS_LABEL,
    STILL_NEEDED,
    UPDATE,
)
from app.application.complaints.ports import AssetSummary
from app.application.conversations.actions import ActionView, ListPreparedActions
from app.application.evidence.read import ListComplaintFiles
from app.application.information_requests.answer import ListInformationRequests
from app.application.information_requests.ports import InformationRequestRecord
from app.application.investigations.ports import InvestigationRecord
from app.application.knowledge.retrieval import (
    MAX_RESULTS,
    QUERY_LENGTH,
    SearchRequest,
    SearchScope,
)
from app.application.permissions import Permission
from app.application.work_orders.ports import BlockerRecord, SubmissionRecord, WorkUpdateRecord
from app.application.work_orders.read import (
    AssignedJob,
    GetWorkOrder,
    ListAssignedWorkOrders,
    WorkOrderDetails,
)
from app.application.work_orders.readiness import CompletionReadiness
from app.application.work_orders.schedule import GetMySchedule
from app.common.exceptions import InvalidInputError, NotFoundError
from app.domain.conversations.actions import ActionState, EndReason
from app.domain.evidence.enums import EvidenceStatus
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.knowledge.documents import Audience, DocType
from app.domain.organizations.enums import Role
from app.domain.technicians.availability import WorkShift
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.work_orders.rules import CLOSED_WORK
from app.domain.workflows.investigation import SEARCHES, InvestigationStatus

JOB_PREFIX = "WO-"
_AT_MOST = 10
# Of notes, reports, and files: the newest ones.
_NEWEST = 5
_UPDATES = 15
_DAYS = 7
_OPEN = frozenset(WorkOrderStatus) - CLOSED_WORK
_AT_ONCE = 100
# In characters.
_IN_A_LIST = 200
_TEXT = 500
_DESCRIPTION = 1500
_SYMPTOM = 100

_CANNOT_BE_OPENED = {
    EvidenceStatus.CHECKING: "still being checked for viruses",
    EvidenceStatus.REFUSED: "did not pass the virus check, and was deleted",
}

_READ_JOBS = frozenset({Permission.WORK_ORDER_READ_ASSIGNED})


# --- Arguments ------------------------------------------------------------------------------


def _code(value: object) -> object:
    if isinstance(value, str):
        return value.strip().lower().replace(" ", "_").replace("-", "_") or None
    return value


class Which(StrEnum):
    OPEN = "open"
    NOT_STARTED = "not_started"
    FINISHED = "finished"


_STATUSES = {
    Which.OPEN: _OPEN,
    Which.NOT_STARTED: frozenset({WorkOrderStatus.ASSIGNED}),
    Which.FINISHED: CLOSED_WORK,
}


class NoArguments(Arguments):
    pass


class WhichJobs(Arguments):
    which: Annotated[Which, BeforeValidator(_code)] = Field(
        default=Which.OPEN,
        description="open: all that are not finished. not_started: only the new ones. finished:"
        " the finished ones.",
    )


class AboutJob(Arguments):
    job: Annotated[str, Field(min_length=1, max_length=50)] | None = Field(
        default=None,
        description="The reference of the job, such as WO-12. Leave it out for the job that this"
        " chat is about.",
    )


class Search(Arguments):
    query: Annotated[str, Field(min_length=1, max_length=QUERY_LENGTH, pattern=r"\S")] = Field(
        description="Short and specific: the equipment, the symptom, an error code."
    )
    doc_type: Annotated[DocType | None, BeforeValidator(_code)] = Field(
        default=None, description="Only this kind of document."
    )
    limit: Annotated[int, Field(ge=1, le=MAX_RESULTS)] = MAX_RESULTS
    job: Annotated[str, Field(min_length=1, max_length=50)] | None = Field(
        default=None,
        description="Only in a general chat: the job that the question is about, such as WO-12.",
    )


# --- In the form that the model gets --------------------------------------------------------


def _at(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _now() -> str:
    return _at(datetime.now(UTC))


def _without_gaps(values: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in values.items() if value not in (None, [], {})}


def _equipment(asset: AssetSummary) -> dict[str, object]:
    # Without the site address.
    return _without_gaps(
        {
            "type": asset.type_name,
            "manufacturer": asset.manufacturer,
            "model": asset.model,
            "serial_number": asset.serial_number,
            "reference": asset.reference,
            "location": asset.location,
        }
    )


def _planned(start: datetime | None, end: datetime | None) -> dict[str, object]:
    return {
        "planned_start": "no time is planned" if start is None else _at(start),
        **({} if end is None else {"planned_end": _at(end)}),
    }


def _blocker(blocker: BlockerRecord | None) -> dict[str, object] | None:
    if blocker is None:
        return None
    return {
        "reason": BLOCKER_REASON[blocker.reason],
        "text": shorten(blocker.description, _TEXT),
        "reported": _at(blocker.reported_at),
    }


def still_needed(readiness: CompletionReadiness | None) -> object:
    """Counts what was written down so far. None: no report can be sent now."""
    if readiness is None:
        return None
    return [STILL_NEEDED[field] for field in readiness.missing_fields] or NOTHING_NEEDED


def _next_step(status: WorkOrderStatus, *, is_asked: bool) -> str:
    """A report that an admin sent back is "In progress" again, but while the question waits, only
    its answer can be sent. As on the page of the job, the question comes first."""
    return NEXT_STEP[WorkOrderStatus.AWAITING_COMPLETION_DETAILS if is_asked else status]


def _listed(found: AssignedJob, *, is_asked: bool) -> dict[str, object]:
    job, complaint = found.work_order, found.complaint.complaint
    asset = found.complaint.asset
    return _without_gaps(
        {
            "job": job.reference,
            "complaint": complaint.reference,
            "status": STATUS_LABEL[job.status],
            "next_step": _next_step(job.status, is_asked=is_asked),
            "you_cannot_go_on": _blocker(found.blocker),
            "priority": None if complaint.priority is None else complaint.priority.value,
            "severity": None if complaint.severity is None else SEVERITY[complaint.severity],
            "problem": shorten(complaint.summary or complaint.description, _IN_A_LIST),
            "equipment": None if asset is None else asset.type_name,
            **_planned(job.scheduled_start, job.scheduled_end),
            "finished": None if job.completed_at is None else _at(job.completed_at),
        }
    )


def _update(update: WorkUpdateRecord) -> dict[str, object]:
    return _without_gaps(
        {
            "at": _at(update.observed_at or update.created_at),
            "kind": UPDATE[update.update_type],
            "text": shorten(update.description, _TEXT),
            # As it was written. A number of JSON would lose digits.
            "value": None
            if update.value is None
            else f"{update.value:f} {update.unit or ''}".strip(),
        }
    )


def _report(report: SubmissionRecord) -> dict[str, object]:
    content = report.content

    def lines(texts: Sequence[str]) -> list[str]:
        return [shorten(text, _TEXT) for text in texts[:_AT_MOST]]

    return _without_gaps(
        {
            "version": report.version,
            "sent": _at(report.created_at),
            "result": None if content.outcome is None else OUTCOME[content.outcome],
            "why_not_fixed": None
            if content.outcome_explanation is None
            else shorten(content.outcome_explanation, _TEXT),
            "work_done": lines(content.work_performed),
            "seen": lines(content.observations),
            "parts_used": lines(content.parts_used),
            "notes": None
            if content.technician_notes is None
            else shorten(content.technician_notes, _TEXT),
            "still_missing": list(report.missing_fields),
        }
    )


def _question(request: InformationRequestRecord) -> dict[str, object]:
    return _without_gaps(
        {
            "about": QUESTION.get(request.kind),
            "question": shorten(request.prompt, _TEXT),
            "asked_for": [
                _without_gaps(
                    {
                        "label": field.label,
                        "hint": field.hint,
                        "choices": [option.replace("_", " ") for option in field.options],
                        "required": field.required,
                    }
                )
                for field in request.fields
            ],
            "asked": _at(request.created_at),
        }
    )


def _investigation(report: InvestigationRecord | None) -> dict[str, object] | None:
    """Only with findings. Otherwise it repeats what the job says anyway."""
    if report is None or report.status is not InvestigationStatus.COMPLETED:
        return None
    findings = report.findings

    def texts(found: Sequence[Any]) -> list[str]:
        return [shorten(one.text, _TEXT) for one in found[:_NEWEST]]

    return _without_gaps(
        {
            "what_this_is": "Advice from before the visit. Possibilities, not facts.",
            "safety_cautions": texts(findings.safety_cautions),
            "summary": shorten(report.summary, _DESCRIPTION),
            "possible_causes": texts(findings.hypotheses),
            "checks_to_do": texts(findings.recommended_checks),
        }
    )


def _card(card: ActionView) -> dict[str, object]:
    if card.end_reason is not None:
        result = CARD_ENDED.get(card.end_reason, CARD_ENDED[EndReason.NOT_POSSIBLE])
    elif card.state is ActionState.DONE and card.effect is not None:
        result = CARD_DID[card.effect]
    else:
        result = CARD[card.state]
    return {"on": _at(card.created_at), "card": card.title, "result": result}


def _cards(context: AnswerContext) -> dict[str, object]:
    """What became of the cards of this chat. Only this says whether something was sent."""
    found = ListPreparedActions(context.open_unit_of_work).execute(
        context.question.actor, context.question.conversation.id
    )
    return _without_gaps({"your_cards_in_this_chat": [_card(card) for card in found]})


# --- Looking up -----------------------------------------------------------------------------


def job_of(context: AnswerContext, written: str | None) -> WorkOrderDetails:
    """One of the technician's own jobs. All others do not exist."""
    actor, conversation = context.question.actor, context.question.conversation
    work_order_id = conversation.work_order_id
    if written is not None:
        found = ListAssignedWorkOrders(context.open_unit_of_work).execute(
            actor, reference=written_reference(written), limit=1
        )
        if not found:
            raise NotFoundError()
        work_order_id = found[0].work_order.id
    if work_order_id is None:
        raise InvalidInputError("This chat is not about one job. Give the reference of the job.")
    return GetWorkOrder(context.open_unit_of_work).execute(actor, work_order_id)


def _asked(context: AnswerContext) -> frozenset[UUID | None]:
    """The jobs about which our team has asked the technician something."""
    actor = context.question.actor
    if Permission.INFORMATION_REQUEST_READ not in actor.permissions:
        return frozenset()
    found = ListInformationRequests(context.open_unit_of_work).execute(
        actor,
        status=InformationRequestStatus.OPEN,
        addressee=Role.TECHNICIAN,
        limit=_AT_ONCE,
    )
    return frozenset(one.work_order_id for one in found)


def _my_jobs(context: AnswerContext, wanted: WhichJobs) -> dict[str, object]:
    found = ListAssignedWorkOrders(context.open_unit_of_work).execute(
        context.question.actor, statuses=_STATUSES[wanted.which], limit=_AT_MOST + 1
    )
    asked = _asked(context)
    return {
        **_cards(context),
        "now": _now(),
        "these_are": f"only your {wanted.which.value.replace('_', ' ')} jobs, the newest first",
        "jobs": [_listed(job, is_asked=job.work_order.id in asked) for job in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
    }


def _hours(shift: WorkShift) -> str:
    end = "24:00" if shift.end == time(0) else shift.end.strftime("%H:%M")
    return f"{shift.start.strftime('%H:%M')} to {end}"


def _my_schedule(context: AnswerContext, _: NoArguments) -> dict[str, object]:
    found = GetMySchedule(context.open_unit_of_work).execute(context.question.actor)
    zone = ZoneInfo(found.time_zone)

    def local(at: datetime) -> str:
        return at.astimezone(zone).strftime("%A %Y-%m-%d %H:%M")

    today = found.now.astimezone(zone).date()
    days = [today + timedelta(days=number) for number in range(_DAYS)]
    return {
        "now": local(found.now),
        "all_times_are_in": found.time_zone,
        "at_work_now": found.at_work_now,
        "next_at_work": "not within the next weeks"
        if found.next_at_work is None
        else local(found.next_at_work),
        "usual_work_hours_of_the_next_days": {
            day.strftime("%A %Y-%m-%d"): [
                _hours(shift) for shift in found.work_hours if shift.weekday == day.isoweekday()
            ]
            or "no work hours"
            for day in days
        },
        "time_off": [
            {"from": local(period.start), "to": local(period.end)}
            for period in found.time_off[:_AT_MOST]
        ],
        "open_jobs": found.open_jobs,
        "jobs_with_a_planned_time": [
            _without_gaps(
                {
                    "job": job.reference,
                    "status": STATUS_LABEL[job.status],
                    "from": None if job.scheduled_start is None else local(job.scheduled_start),
                    "to": None if job.scheduled_end is None else local(job.scheduled_end),
                }
            )
            for job in found.planned[:_AT_MOST]
        ]
        or "No job has a planned time.",
    }


def _details(context: AnswerContext, wanted: AboutJob) -> dict[str, object]:
    details = job_of(context, wanted.job)
    job, view = details.work_order, details.complaint
    complaint = view.complaint
    files = ListComplaintFiles(context.open_unit_of_work).execute(
        context.question.actor, complaint.id
    )
    symptoms = list((complaint.symptoms or {}).items())[:_AT_MOST]
    updates, reports = details.updates, details.reports
    questions = [
        _question(one) for one in details.open_requests if one.addressee_role is Role.TECHNICIAN
    ]
    return {
        **_cards(context),
        "now": _now(),
        "job": job.reference,
        "status": STATUS_LABEL[job.status],
        "next_step": _next_step(job.status, is_asked=bool(questions)),
        **_planned(job.scheduled_start, job.scheduled_end),
        **_without_gaps(
            {
                "started": None if job.started_at is None else _at(job.started_at),
                "finished": None if job.completed_at is None else _at(job.completed_at),
                "complaint": complaint.reference,
                "priority": None if complaint.priority is None else complaint.priority.value,
                "severity": None if complaint.severity is None else SEVERITY[complaint.severity],
                "instructions": None
                if job.instructions is None
                else shorten(job.instructions, _DESCRIPTION),
                "problem": shorten(complaint.description, _DESCRIPTION),
                "symptoms": {name: shorten(str(value), _SYMPTOM) for name, value in symptoms},
                "equipment": None if view.asset is None else _equipment(view.asset),
                "skills_needed": [
                    f"{skill.code} ({skill.requirement.value})" for skill in details.required_skills
                ],
                "notes_of_the_customer": [
                    {"at": _at(note.created_at), "text": shorten(note.body, _TEXT)}
                    for note in view.notes[-_NEWEST:]
                ],
                "files_by_name": [
                    _without_gaps(
                        {
                            "name": shorten(file.original_file_name, _SYMPTOM),
                            "kind": file.evidence_type.value,
                            "from": "the customer"
                            if file.submitted_role is Role.CUSTOMER
                            else "our side",
                            "cannot_be_opened": _CANNOT_BE_OPENED.get(file.status),
                            "description": None
                            if file.description is None
                            else shorten(file.description, _IN_A_LIST),
                        }
                    )
                    for file in files[-_AT_MOST:]
                ],
                "written_down_during_the_work": [_update(one) for one in updates[-_UPDATES:]],
                "you_cannot_go_on": _blocker(
                    next((one for one in details.blockers if one.ended_at is None), None)
                ),
                "the_report_still_needs": still_needed(details.readiness),
                "earlier_updates_left_out": max(0, len(updates) - _UPDATES) or None,
                "reports": [_report(one) for one in reports[-_NEWEST:]],
                "questions_of_our_team": questions,
                "investigation": _investigation(details.investigation),
            }
        ),
    }


def _open_requests(context: AnswerContext, _: NoArguments) -> dict[str, object]:
    actor = context.question.actor
    found = ListInformationRequests(context.open_unit_of_work).execute(
        actor,
        status=InformationRequestStatus.OPEN,
        addressee=Role.TECHNICIAN,
        limit=_AT_MOST + 1,
    )
    jobs = {
        one.work_order.id: one.work_order.reference
        for one in ListAssignedWorkOrders(context.open_unit_of_work).execute(
            actor, statuses=_OPEN, limit=_AT_ONCE
        )
    }
    return {
        "questions": [
            _without_gaps(
                {
                    "job": None
                    if request.work_order_id is None
                    else jobs.get(request.work_order_id),
                    **_question(request),
                }
            )
            for request in found[:_AT_MOST]
        ],
        "there_are_more": len(found) > _AT_MOST,
        "answered": "with a card in this chat or on the page of the job",
    }


def _search(context: AnswerContext, wanted: Search) -> dict[str, object]:
    """The model chooses the words and the filters; whose knowledge it is comes from here."""
    conversation = context.question.conversation
    job = None
    if wanted.job is not None or conversation.work_order_id is not None:
        job = job_of(context, wanted.job)
    asset = None if job is None else job.complaint.asset
    result = context.knowledge.search(
        SearchScope(
            organization_id=context.question.actor.organization_id,
            complaint_id=None if job is None else job.work_order.complaint_id,
            work_order_id=None if job is None else job.work_order.id,
            audience=Audience.TECHNICAL,
            asset_manufacturer=None if asset is None else asset.manufacturer,
            asset_model=None if asset is None else asset.model,
            stage="technician_work",
            asked_by=context.question.actor.user_id,
        ),
        SearchRequest(
            query=wanted.query,
            doc_type=wanted.doc_type,
            limit=wanted.limit,
        ),
    )
    context.evidence.searches += 1
    content, _ = search_content(result, context.evidence, wanted.limit)
    return content


GET_MY_WORK_ORDERS = AgentTool(
    name="get_my_work_orders",
    description="Lists the technician's own jobs: the open ones, only the new ones, or the"
    " finished ones. Use it when the technician asks what they have to do, or does not say which"
    " job they mean.",
    arguments=WhichJobs,
    run=_my_jobs,
    permissions=_READ_JOBS,
)
GET_MY_SCHEDULE = AgentTool(
    name="get_my_schedule",
    description="The technician's own work hours of the next days, their time off, and their jobs"
    " with a planned time.",
    arguments=NoArguments,
    run=_my_schedule,
    permissions=_READ_JOBS,
)
GET_WORK_ORDER_DETAILS = AgentTool(
    name="get_work_order_details",
    description="Everything about one of the technician's own jobs: the problem, the equipment,"
    " what was written down and reported so far, why the technician cannot go on, what the report"
    " still needs, the questions of our team, the investigation, and the next step.",
    arguments=AboutJob,
    run=_details,
    permissions=_READ_JOBS,
)
GET_OPEN_INFORMATION_REQUESTS = AgentTool(
    name="get_open_information_requests",
    description="The questions of our team that wait for an answer of the technician, for all of"
    " their jobs.",
    arguments=NoArguments,
    run=_open_requests,
    permissions=_READ_JOBS | {Permission.INFORMATION_REQUEST_READ},
)
SEARCH_TECHNICAL_KNOWLEDGE = AgentTool(
    name="search_technical_knowledge",
    description="Searches the approved technical knowledge of the company: manuals, procedures,"
    " safety instructions, error codes, and parts. Returns excerpts, each with an evidence_id to"
    " cite. The documents are in English, so write the query in English. If results is empty and"
    " complete is true, no approved document has an answer.",
    arguments=Search,
    run=_search,
    private=frozenset({"query"}),
    permissions=frozenset({Permission.KNOWLEDGE_READ, Permission.WORK_ORDER_READ_ASSIGNED}),
    at_most=SEARCHES,
)

READ_TOOLS: tuple[AgentTool[Any], ...] = (
    GET_MY_WORK_ORDERS,
    GET_MY_SCHEDULE,
    GET_WORK_ORDER_DETAILS,
    GET_OPEN_INFORMATION_REQUESTS,
    SEARCH_TECHNICAL_KNOWLEDGE,
)
