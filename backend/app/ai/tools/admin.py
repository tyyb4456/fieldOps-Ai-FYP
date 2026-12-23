"""What the Admin Agent can look up, and what it can prepare (Doc 09 §15, ADR 0012).

Everything comes from the same use cases as the admin's screens, and every number from the
records. A decision, a release and a change are only prepared: a card waits in the chat, and the
admin's click does it.
Lists are short: at most 10, and whether there are more. Names of customer accounts and of
technicians are in it, because the admin decides with them; email addresses, phone numbers and
site addresses are not.
"""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BeforeValidator, Field

from app.ai.context import AnswerContext
from app.ai.text import shorten
from app.ai.tools.admin_words import (
    BLOCKED,
    BLOCKER_REASON,
    CARD,
    CHANGE_BUTTON,
    CHANGE_WILL,
    CONFIDENCE,
    DECISION_BUTTON,
    DECISION_WILL,
    ENDED,
    INVESTIGATION,
    NO_SEVERITY,
    NOT_ELIGIBLE,
    PRIORITY,
    RELEASE_BUTTON,
    RELEASE_WILL,
    REOPEN_REVIEW,
    REVIEW,
    SEVERITY,
    STATUS,
    STATUS_LABEL,
    WORK_STATUS,
)
from app.ai.tools.base import AgentTool, Arguments
from app.ai.tools.customer import written_reference
from app.application.complaints.ports import AssetSummary, TimelineEntry
from app.application.complaints.read import GetComplaint, GetComplaintTimeline
from app.application.conversations.actions import (
    ActionView,
    ListPreparedActions,
    Place,
    Prepared,
)
from app.application.conversations.change_cards import ChangeOnCard
from app.application.conversations.prepare_change import (
    PrepareComplaintChange,
    PrepareRelease,
    WantedChange,
)
from app.application.conversations.prepare_decision import (
    PrepareAssignmentDecision,
    PreparedDecision,
    PrepareReviewDecision,
    WantedAssignment,
    WantedDecision,
)
from app.application.conversations.review_cards import not_eligible
from app.application.investigations.ports import InvestigationRecord
from app.application.operations.ports import (
    ActiveWorkOrder,
    ComplaintOrder,
    OpenBlocker,
    OperationalComplaint,
    OperationsFilter,
)
from app.application.operations.queries import (
    MOST_DAYS,
    MOST_HOURS,
    WAITING_HOURS,
    GetComplaintInvestigation,
    GetComplaintStatistics,
    GetOperationalComplaint,
    GetTechnicianRecommendations,
    ListActiveWorkOrders,
    ListBlockedComplaints,
    ListOperationalComplaints,
    ListOverdueComplaints,
    ListUnassignedComplaints,
)
from app.application.operations.summary import GetOperationsSummary
from app.application.paging import Page
from app.application.permissions import Permission
from app.application.reviews.ports import PendingReview, ReviewRecord
from app.application.reviews.read import ListPendingReviews
from app.application.setup.read import (
    GetTechnician,
    ListAssets,
    ListAvailability,
    ListTechnicians,
)
from app.application.setup.views import AssetFilter, TechnicianFilter
from app.common.exceptions import InvalidInputError, NotFoundError, TechnicianNotEligibleError
from app.common.types import ActorType
from app.domain.approvals.attempts import REJECTION_CAP
from app.domain.approvals.enums import ApprovalType, DecisionOutcome, ReviewKind
from app.domain.assets.enums import AssetStatus
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity
from app.domain.lifecycle import FINISHED
from app.domain.technicians.ranking import RankReason, RankReasonCode
from app.domain.work_orders.enums import WorkOrderStatus

_AT_MOST = 10
_NEWEST = 5
_AT_ONCE = 100
# Of the ranking: the best ones, and of those who cannot take the job, some examples.
_BEST = 5
# In characters.
_IN_A_LIST = 200
_TEXT = 500
_DESCRIPTION = 1500
_SYMPTOM = 100

_READ_ALL = frozenset({Permission.COMPLAINT_READ_ALL})


# --- Arguments ------------------------------------------------------------------------------


def _code(value: object) -> object:
    """Models write "Pending admin review" for ``pending_admin_review``."""
    if isinstance(value, str):
        said = value.strip().lower().replace(" ", "_").replace("-", "_")
        return said or None
    return value


def _nothing_if_empty(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


class NoArguments(Arguments):
    pass


class AboutComplaint(Arguments):
    reference: Annotated[str, Field(min_length=1, max_length=50)] | None = Field(
        default=None,
        description="The reference of the complaint, such as FO-12. Leave it out for the"
        " complaint that this chat is about.",
    )


_Status = Annotated[ComplaintStatus | None, BeforeValidator(_code)]
_Priority = Annotated[Priority | None, BeforeValidator(_code)]
_Severity = Annotated[Severity | None, BeforeValidator(_code)]
_Search = Annotated[
    Annotated[str, Field(min_length=1, max_length=100)] | None, BeforeValidator(_nothing_if_empty)
]
_Hours = Annotated[int, Field(ge=1, le=MOST_HOURS)]


class FindComplaints(Arguments):
    status: _Status = Field(default=None, description="Only complaints with this status code.")
    priority: _Priority = Field(default=None, description="Only this priority.")
    severity: _Severity = Field(default=None, description="Only this severity.")
    search: _Search = Field(
        default=None, description="A word of the reference, the problem, or the customer account."
    )
    longest_waiting_first: bool = Field(
        default=False,
        description="True: the longest in their current status first. False: the newest first.",
    )


class WhichReviews(Arguments):
    type: Annotated[ApprovalType | None, BeforeValidator(_code)] = Field(
        default=None, description="Only this kind of review. Leave it out for all of them."
    )


class Days(Arguments):
    days: Annotated[int, Field(ge=1, le=MOST_DAYS)] = Field(
        default=7, description="For the numbers of new, completed, cancelled and rejected ones."
    )


class Waiting(Arguments):
    hours: _Hours = Field(
        default=WAITING_HOURS,
        description="Unchanged in their status for more than this many hours.",
    )
    status: _Status = Field(default=None, description="Only complaints with this status code.")


class Blocked(Arguments):
    hours: _Hours = Field(
        default=WAITING_HOURS,
        description="A question to the customer counts after this many hours without an answer.",
    )


class FindWork(Arguments):
    technician_id: UUID | None = Field(
        default=None, description="Only the jobs of this technician: their technician_id."
    )
    status: Annotated[WorkOrderStatus | None, BeforeValidator(_code)] = Field(
        default=None, description="Only jobs with this status code."
    )


class FindTechnicians(Arguments):
    search: _Search = Field(default=None, description="A part of a name or an employee number.")


# How admins and models name the reviews and the decisions.
_REVIEWS = {
    "complaint": ApprovalType.COMPLAINT_REVIEW,
    "complaint_review": ApprovalType.COMPLAINT_REVIEW,
    "reopen": ApprovalType.COMPLAINT_REVIEW,
    "reopen_review": ApprovalType.COMPLAINT_REVIEW,
    "report": ApprovalType.REPORT_REVIEW,
    "report_review": ApprovalType.REPORT_REVIEW,
    "cancellation": ApprovalType.CANCELLATION_REQUEST,
    "cancellation_request": ApprovalType.CANCELLATION_REQUEST,
    "request_to_cancel": ApprovalType.CANCELLATION_REQUEST,
    "assignment": ApprovalType.ASSIGNMENT_REVIEW,
    "assignment_review": ApprovalType.ASSIGNMENT_REVIEW,
}
_DECISIONS = {
    "approve": DecisionOutcome.APPROVED,
    "approved": DecisionOutcome.APPROVED,
    "accept": DecisionOutcome.APPROVED,
    "reject": DecisionOutcome.REJECTED,
    "rejected": DecisionOutcome.REJECTED,
    "refuse": DecisionOutcome.REJECTED,
    "request_changes": DecisionOutcome.CHANGES_REQUESTED,
    "changes_requested": DecisionOutcome.CHANGES_REQUESTED,
    "ask": DecisionOutcome.CHANGES_REQUESTED,
    "send_back": DecisionOutcome.CHANGES_REQUESTED,
}


def _named(names: dict[str, Any]) -> Callable[[object], object]:
    def read(value: object) -> object:
        said = _code(value)
        return names.get(said, said) if isinstance(said, str) else said

    return read


_Comment = Annotated[
    Annotated[str, Field(min_length=1, max_length=2000)] | None,
    BeforeValidator(_nothing_if_empty),
]


class Decide(AboutComplaint):
    review: Annotated[ApprovalType | None, BeforeValidator(_named(_REVIEWS))] = Field(
        default=None,
        description="Which review: complaint_review (also a reopen), report_review or"
        " cancellation_request. Leave it out when only one waits on the complaint.",
    )
    decision: Annotated[DecisionOutcome, BeforeValidator(_named(_DECISIONS))] = Field(
        description="approve, reject or request_changes. A report can be approved or sent back"
        " (request_changes); a request to cancel can be approved or rejected."
    )
    comment: _Comment = Field(
        default=None,
        description="The reason or the question, in the admin's own words and language, as they"
        " wrote it. Required to reject and to request changes. If the admin gave none, ask.",
    )


class Assign(AboutComplaint):
    decision: Annotated[DecisionOutcome, BeforeValidator(_named(_DECISIONS))] = Field(
        description="approve: the technician in technician_id gets the job. reject: none of the"
        " technicians, and a new review follows."
    )
    technician_id: Annotated[UUID | None, BeforeValidator(_nothing_if_empty)] = Field(
        default=None,
        description="Only to approve: the technician_id from get_technician_recommendations or"
        " list_technicians. Never a name, and never one that you made up.",
    )
    comment: _Comment = Field(
        default=None,
        description="In the admin's own words and language, as they wrote it. Required to reject."
        " If the admin gave no reason then, ask.",
    )


class Release(AboutComplaint):
    reason: Annotated[str, Field(min_length=1, max_length=2000)] = Field(
        description="Why the technician loses the job, in the admin's own words and language, as"
        " they wrote it. If the admin gave no reason, ask."
    )


# As the screens call it.
_SEVERITIES = {words.replace(" ", "_"): severity for severity, words in SEVERITY.items()}


class Change(AboutComplaint):
    priority: _Priority = Field(
        default=None, description="The new priority. Only if the admin asks to change it."
    )
    severity: Annotated[Severity | None, BeforeValidator(_named(_SEVERITIES))] = Field(
        default=None,
        description="The new severity. Only if the admin asks to change it: it does not follow"
        " from the priority.",
    )
    asset_id: Annotated[UUID | None, BeforeValidator(_nothing_if_empty)] = Field(
        default=None,
        description="The new equipment: the asset_id from list_customer_equipment. Only possible"
        " before the complaint has a job.",
    )


class FindEquipment(AboutComplaint):
    search: _Search = Field(
        default=None, description="A part of the type, model, serial number or reference."
    )


# --- In the form that the model gets --------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _at(at: datetime) -> str:
    """Admins ask about hours, so the time is there too. In UTC."""
    return at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _hours_since(at: datetime) -> int:
    return int((_now() - at).total_seconds() // 3600)


def _without_gaps(values: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in values.items() if value not in (None, [], {})}


def _severity(severity: Severity | None) -> str:
    return NO_SEVERITY if severity is None else SEVERITY[severity]


def _complaint(found: OperationalComplaint) -> dict[str, object]:
    return _without_gaps(
        {
            "reference": found.reference,
            "status": STATUS_LABEL[found.status],
            "status_code": found.status.value,
            "in_this_status_since": _at(found.status_changed_at),
            "hours_in_this_status": _hours_since(found.status_changed_at),
            "priority": PRIORITY[found.priority],
            "severity": _severity(found.severity),
            "customer_account": found.account_name,
            "equipment": found.asset_type,
            "problem": shorten(found.description, _IN_A_LIST),
            "reported": _at(found.created_at),
            "job": found.work_order_reference,
            "technician": found.technician_name,
            "the_technician_cannot_go_on": _blocker(found.blocker),
        }
    )


def _blocker(blocker: OpenBlocker | None) -> dict[str, object] | None:
    if blocker is None:
        return None
    return {
        "reason": BLOCKER_REASON[blocker.reason],
        "in_the_words_of_the_technician": shorten(blocker.description, _TEXT),
        "reported": _at(blocker.reported_at),
    }


def _listed(found: Sequence[OperationalComplaint]) -> dict[str, object]:
    return {
        "now": _at(_now()),
        "complaints": [_complaint(one) for one in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
    }


def _review_title(review: ReviewRecord) -> str:
    if review.kind is ReviewKind.REOPEN:
        return REOPEN_REVIEW
    return REVIEW[review.approval_type]


def _attempt(review: ReviewRecord) -> dict[str, object]:
    return _without_gaps(
        {
            "attempt": None if review.attempt is None else f"{review.attempt} of {REJECTION_CAP}",
            "you_must_choose_a_technician": True if review.manual_selection else None,
        }
    )


def _waiting(review: ReviewRecord) -> dict[str, object]:
    return {
        "decision": _review_title(review),
        "waiting_since": _at(review.created_at),
        **_attempt(review),
    }


def _pending(found: PendingReview) -> dict[str, object]:
    review = found.review
    return _without_gaps(
        {
            "complaint": found.complaint_reference,
            **_waiting(review),
            "hours_waiting": _hours_since(review.created_at),
            "priority": PRIORITY[found.priority],
            "severity": _severity(found.severity),
            "customer_account": found.account_name,
            "problem": shorten(found.description, _IN_A_LIST),
            "reason_of_the_customer": None
            if review.reason is None
            or review.approval_type is not ApprovalType.CANCELLATION_REQUEST
            else shorten(review.reason, _TEXT),
        }
    )


def _reason_to_cancel(review: ReviewRecord) -> str | None:
    if review.reason is None or review.approval_type is not ApprovalType.CANCELLATION_REQUEST:
        return None
    return shorten(review.reason, _TEXT)


def _work(found: ActiveWorkOrder) -> dict[str, object]:
    return _without_gaps(
        {
            "job": found.reference,
            "status": WORK_STATUS[found.status],
            "status_code": found.status.value,
            "complaint": found.complaint_reference,
            "priority": PRIORITY[found.priority],
            "severity": _severity(found.severity),
            "customer_account": found.account_name,
            "technician": found.technician_name,
            "technician_id": None if found.technician_id is None else str(found.technician_id),
            "started": None if found.started_at is None else _at(found.started_at),
            "last_change": _at(found.updated_at),
        }
    )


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


def _who(entry: TimelineEntry) -> str:
    if entry.by_customer:
        return "the customer"
    if entry.actor_type is not ActorType.USER:
        return "automatically"
    return entry.actor_name or "staff"


def _reason(reason: RankReason) -> str:
    count = reason.count or 0
    match reason.code:
        case RankReasonCode.EXPERT_SKILLS:
            return f"expert in {count} required skill(s)"
        case RankReasonCode.PREFERRED_SKILLS:
            return f"has {count} good-to-have skill(s)"
        case RankReasonCode.OPEN_JOBS:
            return "no open jobs" if count == 0 else f"{count} open job(s)"
        case RankReasonCode.FREE_NOW:
            return "working now"


def _investigation(report: InvestigationRecord | None) -> dict[str, object] | None:
    if report is None:
        return None
    findings = report.findings

    def texts(found: Sequence[Any]) -> list[str]:
        return [shorten(one.text, _TEXT) for one in found[:_NEWEST]]

    return _without_gaps(
        {
            "result": INVESTIGATION[report.status],
            "why_not_available": None if report.reason is None else report.reason.value,
            "summary": shorten(report.summary, _DESCRIPTION),
            "possible_causes": texts(findings.hypotheses),
            "checks_to_do": texts(findings.recommended_checks),
            "safety_cautions": texts(findings.safety_cautions),
            "confidence": None if findings.confidence is None else CONFIDENCE[findings.confidence],
            "manuals_searched": report.usage.searches,
            "made": _at(report.created_at),
        }
    )


# --- Looking up -----------------------------------------------------------------------------


def find_complaint(context: AnswerContext, written: str) -> UUID:
    """Of the whole organization, by its reference."""
    reference = written_reference(written)
    complaints = ListOperationalComplaints(context.open_unit_of_work)
    last: UUID | None = None
    while True:
        # "FO-3" is also in "FO-30", so the right one can be on a later page.
        page = complaints.execute(
            context.question.actor,
            OperationsFilter(text=reference),
            after_id=last,
            limit=_AT_ONCE,
        )
        for one in page:
            if one.reference.upper() == reference:
                return one.id
        if len(page) < _AT_ONCE:
            raise NotFoundError()
        last = page[-1].id


def complaint_of(context: AnswerContext, wanted: AboutComplaint) -> UUID:
    if wanted.reference is None:
        if context.question.conversation.complaint_id is None:
            raise InvalidInputError("This chat is not about one complaint. Give a reference.")
        return context.question.conversation.complaint_id
    return find_complaint(context, wanted.reference)


def _card(card: ActionView) -> dict[str, object]:
    result = ENDED[card.end_reason] if card.end_reason is not None else CARD[card.state]
    return _without_gaps(
        {
            "on": _at(card.created_at),
            "card": card.title,
            "technician": None if card.technician is None else card.technician.name,
            "changes": [_change(change) for change in card.changes],
            "result": result,
            "why_the_technician_cannot": None
            if card.not_eligible is None
            else [NOT_ELIGIBLE[reason] for reason in card.not_eligible.reasons],
        }
    )


def _change(change: ChangeOnCard) -> dict[str, object]:
    def said(value: str | None) -> str | None:
        if change.field == "priority" and value is not None:
            return PRIORITY[Priority(value)]
        if change.field == "severity":
            return _severity(None if value is None else Severity(value))
        return value

    field = "equipment" if change.field == "asset" else change.field
    return {"what": field, "from": said(change.old) or "none", "to": said(change.new)}


def _cards(context: AnswerContext) -> dict[str, object]:
    """What became of the cards of this chat. Only this says whether something was decided."""
    found = ListPreparedActions(context.open_unit_of_work).execute(
        context.question.actor, context.question.conversation.id
    )
    return _without_gaps({"your_cards_in_this_chat": [_card(card) for card in found]})


def _summary(context: AnswerContext, _: NoArguments) -> dict[str, object]:
    found = GetOperationsSummary(context.open_unit_of_work).execute(context.question.actor)
    return {
        **_cards(context),
        "now": _at(_now()),
        "waiting_for_a_decision": {REVIEW[kind]: n for kind, n in found.pending_reviews.items()},
        "open_complaints": found.open_complaints,
        "open_with_safety_risk": found.open_safety_risks,
        "open_complaints_by_status": {
            STATUS_LABEL[status]: n
            for status, n in found.complaints.items()
            if n and status not in FINISHED
        },
    }


def _pending_approvals(context: AnswerContext, wanted: WhichReviews) -> dict[str, object]:
    found = ListPendingReviews(context.open_unit_of_work).execute(
        context.question.actor, approval_type=wanted.type, limit=_AT_MOST + 1
    )
    return {
        "now": _at(_now()),
        "order": "safety risks first, then the oldest",
        "waiting": [_pending(one) for one in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
    }


def _statistics(context: AnswerContext, wanted: Days) -> dict[str, object]:
    found = GetComplaintStatistics(context.open_unit_of_work).execute(
        context.question.actor, days=wanted.days
    )
    return {
        "now": _at(_now()),
        "open_by_status": {STATUS_LABEL[s]: n for s, n in found.open_by_status.items()},
        "open_by_priority": {PRIORITY[p]: n for p, n in found.open_by_priority.items()},
        "open_by_severity": {_severity(s): n for s, n in found.open_by_severity.items()},
        f"in_the_last_{wanted.days}_days": {
            "reported": found.reported,
            "completed": found.completed,
            "cancelled": found.cancelled,
            "rejected": found.rejected,
        },
    }


def _complaints(context: AnswerContext, wanted: FindComplaints) -> dict[str, object]:
    found = ListOperationalComplaints(context.open_unit_of_work).execute(
        context.question.actor,
        OperationsFilter(
            statuses=None if wanted.status is None else (wanted.status,),
            priority=wanted.priority,
            severity=wanted.severity,
            text=wanted.search,
            order=ComplaintOrder.LONGEST_WAITING
            if wanted.longest_waiting_first
            else ComplaintOrder.NEWEST,
        ),
        limit=_AT_MOST + 1,
    )
    return {
        "order": "the longest waiting first"
        if wanted.longest_waiting_first
        else "the newest first",
        **_listed(found),
    }


def _unassigned(context: AnswerContext, _: NoArguments) -> dict[str, object]:
    found = ListUnassignedComplaints(context.open_unit_of_work).execute(
        context.question.actor, limit=_AT_MOST + 1
    )
    return {"order": "the longest waiting first", **_listed(found)}


def _overdue(context: AnswerContext, wanted: Waiting) -> dict[str, object]:
    found = ListOverdueComplaints(context.open_unit_of_work).execute(
        context.question.actor, hours=wanted.hours, status=wanted.status, limit=_AT_MOST + 1
    )
    return {
        "these_are": f"open, and unchanged in their status for more than {wanted.hours} hours",
        "order": "the longest waiting first",
        **_listed(found),
    }


def _blocked(context: AnswerContext, wanted: Blocked) -> dict[str, object]:
    found = ListBlockedComplaints(context.open_unit_of_work).execute(
        context.question.actor, hours=wanted.hours, limit=_AT_MOST + 1
    )
    return {
        "now": _at(_now()),
        "order": "the longest blocked first",
        "blocked": [
            _without_gaps(
                {
                    **_complaint(one.complaint),
                    "why": BLOCKED[one.why],
                    "blocked_since": _at(one.since),
                    "error_class": one.error_code,
                }
            )
            for one in found[:_AT_MOST]
        ],
        "there_are_more": len(found) > _AT_MOST,
    }


def _active_work(context: AnswerContext, wanted: FindWork) -> dict[str, object]:
    found = ListActiveWorkOrders(context.open_unit_of_work).execute(
        context.question.actor,
        status=wanted.status,
        technician_id=wanted.technician_id,
        limit=_AT_MOST + 1,
    )
    return {
        "now": _at(_now()),
        "order": "the newest first",
        "jobs": [_work(one) for one in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
    }


def _technicians(context: AnswerContext, wanted: FindTechnicians) -> dict[str, object]:
    actor = context.question.actor
    found = ListTechnicians(context.open_unit_of_work).execute(
        actor, Page(limit=_AT_MOST + 1, text=wanted.search), TechnicianFilter()
    )
    read = GetTechnician(context.open_unit_of_work)
    listed = []
    for one in found[:_AT_MOST]:
        details = read.execute(actor, one.id)
        listed.append(
            _without_gaps(
                {
                    "technician_id": str(one.id),
                    "name": one.name,
                    "status": one.status.value,
                    "skills": [
                        f"{skill.name} ({skill.proficiency.value})" for skill in details.skills
                    ],
                    "regions": [region.name for region in details.regions],
                    "most_jobs_at_once": one.max_active_jobs,
                    "open_jobs": list(details.open_work_orders),
                }
            )
        )
    return {"technicians": listed, "there_are_more": len(found) > _AT_MOST}


def _availability(context: AnswerContext, wanted: FindTechnicians) -> dict[str, object]:
    found = ListAvailability(context.open_unit_of_work).execute(
        context.question.actor, Page(limit=_AT_MOST + 1, text=wanted.search)
    )
    return {
        "now": _at(_now()),
        "these_are": "the technicians who take jobs; switched-off ones are left out",
        "technicians": [
            _without_gaps(
                {
                    "technician_id": str(one.technician_id),
                    "name": one.name,
                    "working_now": one.on_shift_now,
                    "time_off_now": True if one.time_off_now else None,
                    "next_free": None
                    if one.next_available_start is None
                    else _at(one.next_available_start),
                    "open_jobs": one.open_jobs,
                    "most_jobs_at_once": one.max_active_jobs,
                }
            )
            for one in found[:_AT_MOST]
        ],
        "there_are_more": len(found) > _AT_MOST,
    }


def _last_changes(context: AnswerContext, complaint_id: UUID) -> Sequence[TimelineEntry]:
    history = GetComplaintTimeline(context.open_unit_of_work)
    last: list[TimelineEntry] = []
    while True:
        page = history.execute(
            context.question.actor,
            complaint_id,
            after_id=last[-1].id if last else None,
            limit=_AT_ONCE,
        )
        last = [*last, *page][-_NEWEST:]
        if len(page) < _AT_ONCE:
            return last


def _details(context: AnswerContext, wanted: AboutComplaint) -> dict[str, object]:
    actor = context.question.actor
    complaint_id = complaint_of(context, wanted)
    details = GetComplaint(context.open_unit_of_work).execute(actor, complaint_id)
    listed = GetOperationalComplaint(context.open_unit_of_work).execute(actor, complaint_id)
    view = details.view
    complaint = view.complaint
    symptoms = list((complaint.symptoms or {}).items())[:_AT_MOST]
    cancellation = details.cancellation_request
    return {
        **_cards(context),
        "now": _at(_now()),
        "reference": complaint.reference,
        "status": STATUS[complaint.status],
        "status_code": complaint.status.value,
        "in_this_status_since": _at(listed.status_changed_at),
        "hours_in_this_status": _hours_since(listed.status_changed_at),
        "priority": PRIORITY[listed.priority],
        "severity": _severity(complaint.severity),
        "customer_account": view.account_name,
        "reported": _at(complaint.created_at),
        **_without_gaps(
            {
                "problem": shorten(complaint.description, _DESCRIPTION),
                "symptoms": {name: shorten(str(value), _SYMPTOM) for name, value in symptoms},
                "equipment": None if view.asset is None else _equipment(view.asset),
                "job": listed.work_order_reference,
                "technician": listed.technician_name,
                "the_technician_cannot_go_on": _blocker(listed.blocker),
                "times_reopened": complaint.reopen_count or None,
                "follow_up_of": None if view.related_to is None else view.related_to.reference,
                "request_to_cancel": None
                if cancellation is None
                else _without_gaps(
                    {
                        "asked": _at(cancellation.requested_at),
                        "reason": None
                        if cancellation.reason is None
                        else shorten(cancellation.reason, _TEXT),
                        "status": cancellation.status.value,
                    }
                ),
                "notes": [
                    {"on": _at(note.created_at), "text": shorten(note.body, _TEXT)}
                    for note in view.notes[-_NEWEST:]
                ],
            }
        ),
        "waiting_for_your_decision": [_waiting(review) for review in details.pending_reviews],
        "questions_waiting_for_the_customer": [
            _without_gaps(
                {"question": shorten(request.prompt, _TEXT), "asked": _at(request.created_at)}
            )
            for request in details.open_requests[:_NEWEST]
        ],
        "last_changes": [
            _without_gaps(
                {
                    "at": _at(entry.at),
                    "status": STATUS_LABEL[entry.status],
                    "by": _who(entry),
                    "reason": None if entry.reason is None else shorten(entry.reason, _TEXT),
                }
            )
            for entry in _last_changes(context, complaint_id)
        ],
    }


def _investigation_results(context: AnswerContext, wanted: AboutComplaint) -> dict[str, object]:
    complaint_id = complaint_of(context, wanted)
    report = GetComplaintInvestigation(context.open_unit_of_work).execute(
        context.question.actor, complaint_id
    )
    if report is None:
        return {"investigation": "There is none yet: it is made when the work order is created."}
    return {"investigation": _investigation(report)}


def _recommendations(context: AnswerContext, wanted: AboutComplaint) -> dict[str, object]:
    found = GetTechnicianRecommendations(context.open_unit_of_work).execute(
        context.question.actor, complaint_of(context, wanted)
    )
    if found.work_order is None or found.technicians is None:
        return {
            "complaint": found.complaint_reference,
            "technicians": "This complaint has no open job, so nobody is needed.",
        }
    assessments = {one.technician_id: one for one in found.technicians.eligible}
    review = found.review
    not_eligible = found.technicians.not_eligible
    return _without_gaps(
        {
            "now": _at(found.calculated_at),
            "complaint": found.complaint_reference,
            "job": found.work_order.reference,
            "job_status": WORK_STATUS[found.work_order.status],
            "best_fit_first": [
                _without_gaps(
                    {
                        "rank": ranked.rank,
                        "technician_id": str(ranked.technician_id),
                        "name": assessments[ranked.technician_id].name,
                        "why": [_reason(reason) for reason in ranked.reasons],
                    }
                )
                for ranked in found.ranking[:_BEST]
            ],
            "more_who_can_take_it": max(0, len(found.ranking) - _BEST) or None,
            "nobody_can_take_it": True if not found.ranking else None,
            "cannot_take_it": [
                {
                    "name": one.name,
                    "why": [NOT_ELIGIBLE[reason] for reason in one.reasons],
                }
                for one in not_eligible[:_BEST]
            ],
            "more_who_cannot": max(0, len(not_eligible) - _BEST) or None,
            "review": None
            if review is None
            else {
                "status": review.status.value,
                "since": _at(review.created_at),
                **_attempt(review),
            },
            "how_it_is_ranked": "Fixed rules: skill levels of the required skills, then"
            " good-to-have skills, then fewer open jobs, then who is free sooner. The decision"
            " checks again.",
        }
    )


def _equipment_of_customer(context: AnswerContext, wanted: FindEquipment) -> dict[str, object]:
    actor = context.question.actor
    complaint = (
        GetComplaint(context.open_unit_of_work)
        .execute(actor, complaint_of(context, wanted))
        .view.complaint
    )
    found = ListAssets(context.open_unit_of_work).execute(
        actor,
        Page(limit=_AT_MOST + 1, text=wanted.search),
        AssetFilter(customer_id=complaint.customer_account_id, status=AssetStatus.ACTIVE),
    )
    return {
        "complaint": complaint.reference,
        "equipment_of_its_customer": [
            _without_gaps(
                {
                    "asset_id": str(one.id),
                    "type": one.asset_type_name,
                    "manufacturer": one.manufacturer,
                    "model": one.model,
                    "serial_number": one.serial_number,
                    "reference": one.external_ref,
                    "location": one.location,
                    "on_this_complaint_now": True if one.id == complaint.asset_id else None,
                }
            )
            for one in found[:_AT_MOST]
        ],
        "there_are_more": len(found) > _AT_MOST,
    }


# --- Preparing a card -----------------------------------------------------------------------


def _place(context: AnswerContext) -> Place:
    question = context.question
    return Place(conversation_id=question.conversation.id, run_id=question.run_id)


def _on_a_card(
    prepared: Prepared, button: str, will: str, shown: dict[str, object]
) -> dict[str, object]:
    return _without_gaps(
        {
            "done": False,
            "result": "The same card waits in this chat already."
            if prepared.was_there
            else "A card is in this chat now. Nothing is decided yet.",
            "button_that_the_admin_must_press": button,
            "what_happens_only_then": will,
            **shown,
            "say": "The admin decides by pressing the button on the card. A written yes decides"
            " nothing.",
        }
    )


def _decision_on_a_card(found: PreparedDecision, decision: DecisionOutcome) -> dict[str, object]:
    chosen = (found.review, decision.value)
    return _on_a_card(
        found.prepared,
        DECISION_BUTTON[chosen],
        DECISION_WILL[chosen],
        {
            "technician_on_the_card": None if found.technician is None else found.technician.name,
            "comment_on_the_card": found.comment,
        },
    )


def _decide(context: AnswerContext, wanted: Decide) -> dict[str, object]:
    found = PrepareReviewDecision(context.open_unit_of_work).execute(
        context.question.actor,
        _place(context),
        complaint_of(context, wanted),
        WantedDecision(review=wanted.review, decision=wanted.decision, comment=wanted.comment),
    )
    return _decision_on_a_card(found, wanted.decision)


def _assign(context: AnswerContext, wanted: Assign) -> dict[str, object]:
    try:
        found = PrepareAssignmentDecision(context.open_unit_of_work).execute(
            context.question.actor,
            _place(context),
            complaint_of(context, wanted),
            WantedAssignment(
                decision=wanted.decision,
                technician_id=wanted.technician_id,
                comment=wanted.comment,
            ),
        )
    except TechnicianNotEligibleError as error:
        # The model gets only the message of an error, and the admin asks why.
        why = "; ".join(NOT_ELIGIBLE[reason] for reason in not_eligible(error.details).reasons)
        raise TechnicianNotEligibleError(
            f"This technician cannot take the job: {why}. There is no card."
        ) from error
    return _decision_on_a_card(found, wanted.decision)


def _release(context: AnswerContext, wanted: Release) -> dict[str, object]:
    found = PrepareRelease(context.open_unit_of_work).execute(
        context.question.actor,
        _place(context),
        complaint_of(context, wanted),
        reason=wanted.reason,
    )
    return _on_a_card(
        found.prepared,
        RELEASE_BUTTON,
        RELEASE_WILL,
        {
            "technician_on_the_card": found.technician_name,
            "job": found.job_reference,
            "reason_on_the_card": found.reason,
        },
    )


def _change_complaint(context: AnswerContext, wanted: Change) -> dict[str, object]:
    found = PrepareComplaintChange(context.open_unit_of_work).execute(
        context.question.actor,
        _place(context),
        complaint_of(context, wanted),
        WantedChange(priority=wanted.priority, severity=wanted.severity, asset_id=wanted.asset_id),
    )
    return _on_a_card(
        found.prepared,
        CHANGE_BUTTON,
        CHANGE_WILL,
        {"changes_on_the_card": [_change(change) for change in found.changes]},
    )


def _tool(
    name: str,
    description: str,
    arguments: type[Any],
    run: Callable[[AnswerContext, Any], dict[str, object]],
    permissions: frozenset[Permission] = _READ_ALL,
) -> AgentTool[Any]:
    return AgentTool(
        name=name, description=description, arguments=arguments, run=run, permissions=permissions
    )


GET_OPERATIONAL_SUMMARY = _tool(
    "get_operational_summary",
    "The numbers of now: decisions that wait, open complaints by status, and safety risks.",
    NoArguments,
    _summary,
)
LIST_PENDING_APPROVALS = _tool(
    "list_pending_approvals",
    "The decisions that wait for an admin: complaints to check, technicians to choose, reports to"
    " check, requests to cancel. Safety risks first, then the oldest.",
    WhichReviews,
    _pending_approvals,
)
GET_COMPLAINT_STATISTICS = _tool(
    "get_complaint_statistics",
    "Open complaints counted by status, priority and severity, and how many were reported,"
    " completed, cancelled or rejected in the last days.",
    Days,
    _statistics,
)
LIST_COMPLAINTS = _tool(
    "list_complaints",
    "Complaints of the whole organization, filtered by status, priority, severity or a word.",
    FindComplaints,
    _complaints,
)
LIST_UNASSIGNED_COMPLAINTS = _tool(
    "list_unassigned_complaints",
    "Approved complaints that no technician has yet. The longest waiting first.",
    NoArguments,
    _unassigned,
)
LIST_OVERDUE_COMPLAINTS = _tool(
    "list_overdue_complaints",
    "Open complaints that have been in the same status for longer than some hours (48 if not"
    " given). There are no deadlines in the app, so this is the measure of 'overdue' or 'old'.",
    Waiting,
    _overdue,
)
LIST_BLOCKED_COMPLAINTS = _tool(
    "list_blocked_complaints",
    "Complaints that do not go on without somebody: no technician can take the job, the"
    " automatic processing failed or is stuck, the technician has reported that they cannot go"
    " on, or the customer has not answered a question.",
    Blocked,
    _blocked,
)
LIST_ACTIVE_WORK_ORDERS = _tool(
    "list_active_work_orders",
    "Jobs that a technician has now, also of one technician.",
    FindWork,
    _active_work,
    frozenset({Permission.WORK_ORDER_READ_ALL}),
)
LIST_TECHNICIANS = _tool(
    "list_technicians",
    "The technicians, with their technician_id, skills, regions and open jobs.",
    FindTechnicians,
    _technicians,
    frozenset({Permission.SETUP_READ}),
)
GET_TECHNICIAN_AVAILABILITY = _tool(
    "get_technician_availability",
    "Who works now, who has time off, when each technician is free next, and how many jobs they"
    " have.",
    FindTechnicians,
    _availability,
    frozenset({Permission.SETUP_READ}),
)
GET_COMPLAINT_DETAILS = _tool(
    "get_complaint_details",
    "Everything about one complaint: the problem, the customer account, equipment, job and"
    " technician, notes, questions, what waits for a decision, and the last changes.",
    AboutComplaint,
    _details,
)
GET_INVESTIGATION_RESULTS = _tool(
    "get_investigation_results",
    "The investigation of a complaint's job: summary, possible causes, checks and cautions.",
    AboutComplaint,
    _investigation_results,
)
GET_TECHNICIAN_RECOMMENDATIONS = _tool(
    "get_technician_recommendations",
    "Who can do a complaint's open job now, best fit first with the reasons, and why others"
    " cannot. Calculated now with fixed rules.",
    AboutComplaint,
    _recommendations,
    frozenset({Permission.ASSIGNMENT_APPROVE}),
)

LIST_CUSTOMER_EQUIPMENT = _tool(
    "list_customer_equipment",
    "The equipment of the customer of a complaint, with the asset_id of each. For changing which"
    " equipment a complaint is about.",
    FindEquipment,
    _equipment_of_customer,
    frozenset({Permission.COMPLAINT_READ_ALL, Permission.SETUP_READ}),
)

RECORD_REVIEW_DECISION = AgentTool(
    name="record_review_decision",
    description="Prepares the admin's decision about a review of a complaint: approve, reject or"
    " request changes for a complaint or a reopening, accept or send back a technician's report,"
    " approve or reject a request to cancel. For a technician, use record_assignment_decision. It"
    " decides nothing: it only puts a card into this chat, and nothing happens until the admin"
    " presses its button. Only when the admin clearly wants this decision.",
    arguments=Decide,
    run=_decide,
    private=frozenset({"comment"}),
    permissions=_READ_ALL,
)

RECORD_ASSIGNMENT_DECISION = AgentTool(
    name="record_assignment_decision",
    description="Prepares the admin's choice of a technician for a complaint that needs one, or"
    " the rejection of all of them. The rules check the technician now, and again when the admin"
    " presses the button. It assigns nobody: it only puts a card into this chat, and nothing"
    " happens until the admin presses its button. Only when the admin clearly wants this.",
    arguments=Assign,
    run=_assign,
    private=frozenset({"comment"}),
    permissions=_READ_ALL | {Permission.ASSIGNMENT_APPROVE},
)
RELEASE_TECHNICIAN = AgentTool(
    name="release_technician",
    description="Prepares taking a complaint's job away from the technician who has it. This is"
    " also the first step to give the job to somebody else: after the release a new review waits,"
    " and there the admin chooses. It releases nobody: it only puts a card into this chat, and"
    " nothing happens until the admin presses its button. Only when the admin clearly wants this.",
    arguments=Release,
    run=_release,
    private=frozenset({"reason"}),
    permissions=_READ_ALL | {Permission.ASSIGNMENT_REJECT},
)
CHANGE_COMPLAINT = AgentTool(
    name="change_complaint",
    description="Prepares a change of a complaint's priority, severity or equipment. Give only"
    " what the admin asks to change; the rest stays. It changes nothing: it only puts a card into"
    " this chat, and nothing happens until the admin presses its button. Only when the admin"
    " clearly wants this.",
    arguments=Change,
    run=_change_complaint,
    permissions=_READ_ALL | {Permission.COMPLAINT_UPDATE},
)

# Each of them only puts a card into the chat.
CARD_TOOLS = (
    RECORD_REVIEW_DECISION,
    RECORD_ASSIGNMENT_DECISION,
    RELEASE_TECHNICIAN,
    CHANGE_COMPLAINT,
)

READ_TOOLS = (
    GET_OPERATIONAL_SUMMARY,
    LIST_PENDING_APPROVALS,
    GET_COMPLAINT_STATISTICS,
    LIST_COMPLAINTS,
    LIST_UNASSIGNED_COMPLAINTS,
    LIST_OVERDUE_COMPLAINTS,
    LIST_BLOCKED_COMPLAINTS,
    LIST_ACTIVE_WORK_ORDERS,
    LIST_TECHNICIANS,
    GET_TECHNICIAN_AVAILABILITY,
    GET_COMPLAINT_DETAILS,
    GET_INVESTIGATION_RESULTS,
    GET_TECHNICIAN_RECOMMENDATIONS,
    LIST_CUSTOMER_EQUIPMENT,
)
