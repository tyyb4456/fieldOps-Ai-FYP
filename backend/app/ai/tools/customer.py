"""What the Customer Agent can look up."""

from typing import Annotated

from pydantic import Field

from app.ai.context import AnswerContext
from app.ai.tools.base import AgentTool, Arguments
from app.application.complaints.ports import ListedComplaint
from app.application.complaints.read import GetComplaint, ListComplaints
from app.common.exceptions import InvalidInputError, NotFoundError

_AT_MOST = 10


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


def _short(complaint: ListedComplaint) -> dict[str, object]:
    return {
        "reference": complaint.reference,
        "status": complaint.status.value,
        "problem": complaint.summary or complaint.description[:200],
        "equipment": complaint.asset_type,
        "reported_on": complaint.created_at.date().isoformat(),
    }


def _my_complaints(context: AnswerContext, wanted: ListMyComplaints) -> dict[str, object]:
    found = ListComplaints(context.open_unit_of_work).execute(
        context.question.actor, finished=wanted.finished, mine=True, limit=_AT_MOST + 1
    )
    return {
        "complaints": [_short(complaint) for complaint in found[:_AT_MOST]],
        "there_are_more": len(found) > _AT_MOST,
    }


def _complaint_status(context: AnswerContext, wanted: AboutComplaint) -> dict[str, object]:
    actor, open_unit_of_work = context.question.actor, context.open_unit_of_work
    complaint_id = context.question.conversation.complaint_id
    if wanted.reference is not None:
        reference = wanted.reference.strip().upper()
        found = ListComplaints(open_unit_of_work).execute(
            actor, text=reference, mine=True, limit=_AT_MOST
        )
        same = [one.id for one in found if one.reference.upper() == reference]
        if not same:
            # The same answer for one that does not exist and one of somebody else.
            raise NotFoundError()
        complaint_id = same[0]
    if complaint_id is None:
        raise InvalidInputError("This chat is not about one complaint. Give a reference.")
    details = GetComplaint(open_unit_of_work).execute(actor, complaint_id)
    complaint = details.view.complaint
    deadline = details.reopen_deadline
    return {
        "reference": complaint.reference,
        "status": complaint.status.value,
        "reported_on": complaint.created_at.date().isoformat(),
        "last_change_on": complaint.updated_at.date().isoformat(),
        "questions_waiting_for_the_customer": len(details.open_requests),
        "can_be_reopened_until": None if deadline is None else deadline.date().isoformat(),
    }


GET_MY_COMPLAINTS = AgentTool(
    name="get_my_complaints",
    description="Lists the customer's own open complaints, or the finished ones. Use it when the"
    " customer asks what is open or was done, or does not say which complaint they mean.",
    arguments=ListMyComplaints,
    run=_my_complaints,
)
GET_COMPLAINT_STATUS = AgentTool(
    name="get_complaint_status",
    description="The current status of one of the customer's complaints. Use it every time the"
    " customer asks how it is going, because the status can have changed.",
    arguments=AboutComplaint,
    run=_complaint_status,
)
