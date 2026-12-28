"""What the Customer Agent can look up.

Everything comes from the same use cases as the screens of the customer, and is as short as
possible. No names of people, no addresses, and nothing that only the staff may know.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field

from app.ai.context import AnswerContext
from app.ai.investigation.search import search_content
from app.ai.text import shorten
from app.ai.tools.base import AgentTool, Arguments
from app.ai.tools.customer_words import (
    BUTTONS,
    CANCELLATION,
    CARD,
    DID,
    ENDED,
    MATCH,
    SEVERITY,
    STATUS,
)
from app.application.complaints.create import CheckSimilarComplaints, SimilarComplaint
from app.application.complaints.ports import AssetSummary, ListedComplaint, TimelineEntry
from app.application.complaints.read import (
    CancellationRequest,
    GetComplaint,
    GetComplaintTimeline,
    ListComplaints,
    ListOwnAssets,
)
from app.application.conversations.actions import ActionView, ListPreparedActions
from app.application.information_requests.answer import ListInformationRequests
from app.application.information_requests.ports import InformationRequestRecord
from app.application.knowledge.retrieval import (
    MAX_RESULTS,
    QUERY_LENGTH,
    SearchRequest,
    SearchScope,
)
from app.application.permissions import Permission
from app.common.exceptions import InvalidInputError, NotFoundError
from app.common.types import ActorType
from app.domain.complaints.rules import ComplaintAction
from app.domain.conversations.actions import ActionEffect, ActionState
from app.domain.conversations.cards import QUESTION_TITLES
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.knowledge.documents import Audience
from app.domain.organizations.enums import Role

_AT_MOST = 10
# Of changes, notes, and questions: the newest ones.
_NEWEST = 5
_AT_ONCE = 100
_REFERENCE = re.compile(r"([A-Z]+)\W{0,3}(\d+)")
# In characters.
_IN_A_LIST = 200
_TEXT = 500
_DESCRIPTION = 1500
_SYMPTOM = 100


_CARD_ELSEWHERE = {"card_of_the_question": "Not in this chat. Offer to prepare the answer."}


class NoArguments(Arguments):
    pass


class ListMyComplaints(Arguments):
    finished: bool = Field(
        default=False, description="True: the completed, closed and cancelled ones instead."
    )


class AboutComplaint(Arguments):
    reference: Annotated[str, Field(min_length=1, max_length=50)] | None = Field(
        default=None,
        description="The reference of the complaint, as the customer or another tool gives it."
        " Leave it out for the complaint that this chat is about.",
    )


class FindAssets(Arguments):
    search: Annotated[str, Field(min_length=1, max_length=100)] | None = Field(
        default=None,
        description="One word or number to look for, such as a type, model, serial number, or"
        " place. Leave it out for all equipment.",
    )


class AboutAsset(Arguments):
    asset_id: UUID | None = Field(
        default=None,
        description="The asset_id from get_customer_assets. Leave it out for the equipment that"
        " this chat was opened for.",
    )


# --- In the form that the model gets --------------------------------------------------------


class SearchForCustomer(Arguments):
    query: Annotated[str, Field(min_length=1, max_length=QUERY_LENGTH, pattern=r"\S")] = Field(
        description="Short, specific and in English: the equipment, the symptom, an error code."
        " No names and no addresses."
    )
    limit: Annotated[int, Field(ge=1, le=MAX_RESULTS)] = MAX_RESULTS


def _day(at: datetime) -> str:
    return at.astimezone(UTC).date().isoformat()


def _today() -> str:
    """Models do not know it."""
    return _day(datetime.now(UTC))


def _without_gaps(values: dict[str, object]) -> dict[str, object]:
    """What is not known costs only tokens."""
    return {key: value for key, value in values.items() if value not in (None, [], {})}


def _short(complaint: ListedComplaint) -> dict[str, object]:
    return _without_gaps(
        {
            "reference": complaint.reference,
            "status": STATUS[complaint.status],
            "problem": shorten(complaint.summary or complaint.description, _IN_A_LIST),
            "equipment": complaint.asset_type,
            "reported_on": _day(complaint.created_at),
        }
    )


def _equipment(asset: AssetSummary) -> dict[str, object]:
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


def _question(request: InformationRequestRecord) -> dict[str, object]:
    return _without_gaps(
        {
            "complaint": request.complaint_reference,
            "about": QUESTION_TITLES[request.kind],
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
            "asked_on": _day(request.created_at),
            "answer_until": None if request.due_at is None else _day(request.due_at),
        }
    )


def _who(entry: TimelineEntry) -> str:
    if entry.by_customer:
        return "the customer"
    return "our team" if entry.actor_type is ActorType.USER else "automatically"


def _change(entry: TimelineEntry) -> dict[str, object]:
    return _without_gaps(
        {
            "on": _day(entry.at),
            "status": STATUS[entry.status],
            "by": _who(entry),
            "reason": None if entry.reason is None else shorten(entry.reason, _TEXT),
        }
    )


def _cancellation(request: CancellationRequest | None) -> dict[str, object] | None:
    if request is None:
        return None
    return _without_gaps(
        {
            "asked_on": _day(request.requested_at),
            "reason": None if request.reason is None else shorten(request.reason, _TEXT),
            "result": CANCELLATION[request.status],
            "answer": None if request.answer is None else shorten(request.answer, _TEXT),
        }
    )


def _card(card: ActionView) -> dict[str, object]:
    if card.end_reason is not None:
        result = ENDED[card.end_reason]
    elif card.state is ActionState.DONE and card.effect is not None:
        result = DID[card.effect]
        if card.effect is ActionEffect.CREATED:
            result = f"{result} Its reference is {card.complaint_reference}."
    else:
        result = CARD[card.state]
    return {"on": _day(card.created_at), "card": card.title, "result": result}


def _cards(context: AnswerContext) -> dict[str, object]:
    """What became of what the assistant has prepared here. Only this says whether it was done."""
    found = ListPreparedActions(context.open_unit_of_work).execute(
        context.question.actor, context.question.conversation.id
    )
    return _without_gaps({"your_cards_in_this_chat": [_card(card) for card in found]})


def _buttons(actions: Sequence[ComplaintAction]) -> list[str]:
    return [BUTTONS[action] for action in actions if action in BUTTONS]


# --- Looking up -----------------------------------------------------------------------------


def written_reference(text: str) -> str:
    """People and models also write "fo3", "FO 3", or "complaint FO-3."."""
    found = {(letters, int(number)) for letters, number in _REFERENCE.findall(text.upper())}
    if len(found) != 1:
        return text.strip().upper()
    ((letters, number),) = found
    return f"{letters}-{number}"


def written_references(text: str) -> frozenset[str]:
    """All of them, such as in "FO-3 and fo 5"."""
    return frozenset(
        f"{letters}-{int(number)}" for letters, number in _REFERENCE.findall(text.upper())
    )


def complaint_of(context: AnswerContext, wanted: AboutComplaint) -> UUID:
    if wanted.reference is None:
        if context.question.conversation.complaint_id is None:
            raise InvalidInputError("This chat is not about one complaint. Give a reference.")
        return context.question.conversation.complaint_id
    return find_complaint(context, wanted.reference)


def find_complaint(context: AnswerContext, written: str) -> UUID:
    reference = written_reference(written)
    found = ListComplaints(context.open_unit_of_work).execute(
        context.question.actor, reference=reference, mine=True, limit=1
    )
    if not found:
        # The same answer for one that does not exist and one of somebody else.
        raise NotFoundError()
    return found[0].id


def _last_changes(context: AnswerContext, complaint_id: UUID) -> Sequence[TimelineEntry]:
    """The oldest first. The history is read from its beginning."""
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


def _my_complaints(context: AnswerContext, wanted: ListMyComplaints) -> dict[str, object]:
    found = ListComplaints(context.open_unit_of_work).execute(
        context.question.actor, finished=wanted.finished, mine=True, limit=_AT_MOST + 1
    )
    return {
        "today": _today(),
        "these_are": "only the finished ones" if wanted.finished else "only the open ones",
        "complaints": [_short(complaint) for complaint in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
        **_cards(context),
    }


def _complaint_status(context: AnswerContext, wanted: AboutComplaint) -> dict[str, object]:
    details = GetComplaint(context.open_unit_of_work).execute(
        context.question.actor, complaint_of(context, wanted)
    )
    complaint, deadline = details.view.complaint, details.reopen_deadline
    return {
        "reference": complaint.reference,
        "status": STATUS[complaint.status],
        "reported_on": _day(complaint.created_at),
        "last_change_on": _day(complaint.updated_at),
        "questions_waiting_for_the_customer": len(details.open_requests),
        "can_be_reopened_until": None if deadline is None else _day(deadline),
    }


def _complaint_details(context: AnswerContext, wanted: AboutComplaint) -> dict[str, object]:
    complaint_id = complaint_of(context, wanted)
    details = GetComplaint(context.open_unit_of_work).execute(context.question.actor, complaint_id)
    view, deadline = details.view, details.reopen_deadline
    is_this_chat = context.question.conversation.complaint_id == complaint_id
    complaint = view.complaint
    symptoms = list((complaint.symptoms or {}).items())[:_AT_MOST]
    return {
        "today": _today(),
        "reference": complaint.reference,
        "status": STATUS[complaint.status],
        "reported_on": _day(complaint.created_at),
        "last_change_on": _day(complaint.updated_at),
        **_without_gaps(
            {
                "problem": shorten(complaint.description, _DESCRIPTION),
                "symptoms": {name: shorten(str(value), _SYMPTOM) for name, value in symptoms},
                "how_bad": None if complaint.severity is None else SEVERITY[complaint.severity],
                "equipment": None if view.asset is None else _equipment(view.asset),
                "can_be_reopened_until": None if deadline is None else _day(deadline),
                "request_to_cancel": _cancellation(details.cancellation_request),
                "follow_up_of": None if view.related_to is None else view.related_to.reference,
                "followed_up_by": [one.reference for one in view.follow_ups[-_NEWEST:]],
                "notes_of_the_customer": [
                    {"on": _day(note.created_at), "text": shorten(note.body, _TEXT)}
                    for note in view.notes[-_NEWEST:]
                ],
            }
        ),
        "questions_waiting_for_the_customer": [
            _question(request) for request in details.open_requests[:_NEWEST]
        ],
        **(_CARD_ELSEWHERE if details.open_requests and not is_this_chat else {}),
        "last_changes": [_change(entry) for entry in _last_changes(context, complaint_id)],
        "buttons_on_the_page_of_the_complaint": _buttons(details.allowed_actions),
        **_cards(context),
    }


def _open_requests(context: AnswerContext, _: NoArguments) -> dict[str, object]:
    found = ListInformationRequests(context.open_unit_of_work).execute(
        context.question.actor,
        status=InformationRequestStatus.OPEN,
        addressee=Role.CUSTOMER,
        limit=_AT_MOST + 1,
    )
    return {
        "questions": [_question(request) for request in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
    }


def _my_assets(context: AnswerContext, wanted: FindAssets) -> dict[str, object]:
    actor, chosen = context.question.actor, context.question.conversation.asset_id
    assets = ListOwnAssets(context.open_unit_of_work)
    found = assets.execute(actor, text=wanted.search, limit=_AT_MOST + 1)
    result: dict[str, object] = {
        "equipment": [{"asset_id": str(one.id), **_equipment(one)} for one in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
    }
    if chosen is not None:
        # It can be missing in the list, and it can have been switched off since.
        result["this_chat_was_opened_for"] = [
            {"asset_id": str(one.id), **_equipment(one)}
            for one in assets.execute(actor, asset_id=chosen, limit=1)
        ]
    return result


def _similar(context: AnswerContext, wanted: AboutAsset) -> dict[str, object]:
    asset_id = wanted.asset_id or context.question.conversation.asset_id
    if asset_id is None:
        raise InvalidInputError("Say which equipment. get_customer_assets has the asset_id.")
    found = CheckSimilarComplaints(context.open_unit_of_work).execute(
        context.question.actor, asset_id
    )
    return {"similar_complaints": similar_ones(found)}


def similar_ones(found: Sequence[SimilarComplaint]) -> list[dict[str, object]]:
    return [
        {
            "reference": one.reference,
            "status": STATUS[one.status],
            "problem": shorten(one.description, _IN_A_LIST),
            "reported_on": _day(one.created_at),
            "why": MATCH[one.match_reason],
            "buttons_on_the_page_of_the_complaint": _buttons(one.allowed_actions),
        }
        for one in found
    ]


GET_MY_COMPLAINTS = AgentTool(
    name="get_my_complaints",
    description="Lists the customer's own open complaints, or the finished ones. Use it when the"
    " customer asks what is open or was done, or does not say which complaint they mean.",
    arguments=ListMyComplaints,
    run=_my_complaints,
    permissions=frozenset({Permission.COMPLAINT_READ_OWN}),
)
GET_COMPLAINT_STATUS = AgentTool(
    name="get_complaint_status",
    description="Only the current status of one of the customer's complaints.",
    arguments=AboutComplaint,
    run=_complaint_status,
    permissions=frozenset({Permission.COMPLAINT_READ_OWN}),
)
GET_COMPLAINT_DETAILS = AgentTool(
    name="get_complaint_details",
    description="Everything that the customer can see about one of their complaints: the problem,"
    " equipment, notes, questions of our team, last changes with their reasons, and what the"
    " customer can do on its page.",
    arguments=AboutComplaint,
    run=_complaint_details,
    permissions=frozenset({Permission.COMPLAINT_READ_OWN}),
)
GET_OPEN_INFORMATION_REQUESTS = AgentTool(
    name="get_open_information_requests",
    description="The questions of our team that wait for an answer of the customer, for all of"
    " their complaints.",
    arguments=NoArguments,
    run=_open_requests,
    permissions=frozenset({Permission.INFORMATION_REQUEST_READ}),
)
GET_CUSTOMER_ASSETS = AgentTool(
    name="get_customer_assets",
    description="The customer's equipment that our company looks after. The customer can report a"
    " problem with it.",
    arguments=FindAssets,
    run=_my_assets,
    private=frozenset({"search"}),
    permissions=frozenset({Permission.COMPLAINT_CREATE}),
)
CHECK_SIMILAR_COMPLAINTS = AgentTool(
    name="check_similar_complaints",
    description="Complaints about the same equipment that are open or were finished a short time"
    " ago. create_complaint looks for them too, so use this only if the customer asks about them.",
    arguments=AboutAsset,
    run=_similar,
    permissions=frozenset({Permission.COMPLAINT_CREATE}),
)


def _search(context: AnswerContext, wanted: SearchForCustomer) -> dict[str, object]:
    """Only in documents for customers. The model cannot change that."""
    actor, complaint_id = context.question.actor, context.question.conversation.complaint_id
    asset = (
        None
        if complaint_id is None
        else GetComplaint(context.open_unit_of_work).execute(actor, complaint_id).view.asset
    )
    result = context.knowledge.search(
        SearchScope(
            organization_id=actor.organization_id,
            complaint_id=complaint_id,
            audience=Audience.CUSTOMER,
            asset_manufacturer=None if asset is None else asset.manufacturer,
            asset_model=None if asset is None else asset.model,
            stage="customer_chat",
            asked_by=actor.user_id,
        ),
        SearchRequest(query=wanted.query, limit=wanted.limit),
    )
    context.evidence.searches += 1
    content, _ = search_content(result, context.evidence, wanted.limit)
    return content


SEARCH_CUSTOMER_KNOWLEDGE = AgentTool(
    name="search_customer_knowledge",
    description="Searches the documents that the company gives to its customers, such as operating"
    " manuals. Use it for a question about how to use the equipment, or what a sign on it means."
    " Returns excerpts, each with an evidence_id to cite. If results is empty and complete is"
    " true, no document for customers has an answer.",
    arguments=SearchForCustomer,
    run=_search,
    private=frozenset({"query"}),
    permissions=frozenset({Permission.KNOWLEDGE_READ}),
    at_most=2,
)
