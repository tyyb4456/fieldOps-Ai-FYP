"""Answers where no agent does: in tests and demos. It says that it is only a stand-in.

It does not read the message and changes nothing. It looks one thing up, with the same use
cases as the screens and the rights of the person, so it can never show more than they do.
"""

import re
import time
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from app.application.complaints.read import GetComplaint, ListComplaints
from app.application.conversations.run_ports import (
    Output,
    Question,
    TextPiece,
    ToolEnded,
    ToolStarted,
)
from app.application.operations.summary import GetOperationsSummary
from app.application.ports import UnitOfWorkFactory
from app.application.work_orders.read import GetWorkOrder, ListAssignedWorkOrders
from app.common.exceptions import AppError
from app.domain.conversations.enums import ToolStatus
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import WorkOrderStatus

_INTRO = (
    "I am only a stand-in, because the assistant is not ready yet. I cannot understand your"
    " message and I cannot change anything. But I can look something up for you.\n\n"
)
_NOT_FOUND = "Sorry, I could not look that up now."
_AT_MOST = 5
_OPEN_JOBS = frozenset(WorkOrderStatus) - {WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELLED}


@dataclass(frozen=True, slots=True)
class _Lookup:
    # One of the names in Doc 09 §15.
    tool: str
    find: Callable[[], str]
    arguments: Mapping[str, object] = field(default_factory=dict)


def _words(status: StrEnum) -> str:
    return status.value.replace("_", " ")


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


class StandInResponder:
    """Implements ``Responder``."""

    name = "stand_in"
    roles = frozenset(Role)

    def __init__(self, open_unit_of_work: UnitOfWorkFactory, *, pause_s: float = 0.03) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._pause_s = pause_s

    def answer(self, question: Question) -> Generator[Output]:
        yield from self._speak(_INTRO)
        lookup = self._choose(question)
        yield ToolStarted("1", lookup.tool, lookup.arguments)
        try:
            found = lookup.find()
        except AppError as error:
            yield ToolEnded("1", ToolStatus.FAILED, error.code)
            found = _NOT_FOUND
        else:
            yield ToolEnded("1")
        yield from self._speak(found)

    def _speak(self, text: str) -> Generator[Output]:
        """Word by word, so the stream looks like the one of a real answer."""
        for word in re.findall(r"\S+\s*", text):
            yield TextPiece(word)
            time.sleep(self._pause_s)

    def _choose(self, question: Question) -> _Lookup:
        actor, conversation = question.actor, question.conversation
        uow = self._open_unit_of_work

        def complaint() -> str:
            assert conversation.complaint_id is not None  # noqa: S101 - checked below
            details = GetComplaint(uow).execute(actor, conversation.complaint_id)
            found = details.view.complaint
            answer = f"Complaint {found.reference} has the status “{_words(found.status)}”."
            if conversation.role is Role.ADMIN:
                waiting = len(details.pending_reviews)
                answer += f" {_count(waiting, 'decision waits', 'decisions wait')} for an admin."
            return answer

        def own_complaints() -> str:
            found = ListComplaints(uow).execute(actor, finished=False, limit=_AT_MOST)
            names = ", ".join(one.reference for one in found)
            known = f"Your open complaints: {names}." if found else "You have no open complaints."
            return f"{known} To report a new problem, use the form “Report a problem”."

        def job() -> str:
            assert conversation.work_order_id is not None  # noqa: S101 - checked below
            details = GetWorkOrder(uow).execute(actor, conversation.work_order_id)
            return (
                f"Job {details.work_order.reference} has the status"
                f" “{_words(details.work_order.status)}”. It is about complaint"
                f" {details.complaint.complaint.reference}."
            )

        def own_jobs() -> str:
            found = ListAssignedWorkOrders(uow).execute(actor, statuses=_OPEN_JOBS, limit=_AT_MOST)
            names = ", ".join(one.work_order.reference for one in found)
            return f"Your open jobs: {names}." if found else "You have no open jobs."

        def summary() -> str:
            numbers = GetOperationsSummary(uow).execute(actor)
            waiting = sum(numbers.pending_reviews.values())
            return (
                f"There are {_count(numbers.open_complaints, 'open complaint', 'open complaints')}"
                f" and {_count(waiting, 'pending decision', 'pending decisions')}."
            )

        if conversation.work_order_id is not None:
            return _Lookup(
                "get_work_order_details", job, {"work_order_id": str(conversation.work_order_id)}
            )
        if conversation.complaint_id is not None:
            tool = (
                "get_complaint_status"
                if conversation.role is Role.CUSTOMER
                else "get_complaint_details"
            )
            return _Lookup(tool, complaint, {"complaint_id": str(conversation.complaint_id)})
        if conversation.role is Role.CUSTOMER:
            return _Lookup("get_my_complaints", own_complaints)
        if conversation.role is Role.TECHNICIAN:
            return _Lookup("get_my_work_orders", own_jobs)
        return _Lookup("get_operational_summary", summary)
