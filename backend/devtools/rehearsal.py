"""The stand-in, with which people can also try the actions of the Customer Agent without a model.

A customer writes the name of a tool and the text for it:

    /cancel_complaint We bought a new one.
    /reopen_complaint It leaks again.
    /submit_requested_information Room 204.
    /submit_requested_information {"fixed": false, "answer": "It still leaks."}
    /add_complaint_note It is louder now.
    /create_complaint The pump is very loud.
    /create_complaint {"equipment": "DEMO-PUMP-1", "description": "The pump is very loud."}
    /search_customer_knowledge red light

Each text of a new problem must be in the message, word for word, as with the real agent. A number
in "equipment" is looked up for you. Without it, the equipment counts as not on the list.

Then the real agent works with a model that says exactly this. So the tools, the cards, and the
rights are the real ones, and only the model is not. Every other message gets the stand-in.

An admin can use every tool of the Admin Agent in the same way, with JSON or with nothing:

    /get_operational_summary
    /list_overdue_complaints {"hours": 24}
    /record_review_decision {"reference": "FO-3", "decision": "reject", "comment": "Not ours."}
    /record_assignment_decision {"reference": "FO-3", "decision": "approve", "technician": "Deniz"}
    /release_technician He is ill.
    /change_complaint {"reference": "FO-3", "priority": "urgent"}
    /change_complaint {"equipment": "DEMO-AC-1"}

A name in "technician" and a number in "equipment" are looked up for you. A tool that only reads
answers with what it has found, as the model would get it.

A technician can use every tool of the Technician Agent:

    /get_my_work_orders
    /get_my_schedule
    /get_work_order_details WO-3
    /search_technical_knowledge E4 on a pump
    /record_technician_observation The filter is dirty.
    /record_technician_observation {"kind": "measurement", "text": "Pressure 2.50 bar",
        "value": "2.50", "unit": "bar"}
    /record_parts_used Seal 12 mm

The last two save at once, on the job of this chat, or on the only one that is under way.

    /report_blocker I have no key for the cellar.
    /report_blocker {"reason": "no_access", "text": "I have no key for the cellar."}
    /attach_evidence
    /submit_completion_details {"fixed": true, "fixed_words": "It works again",
        "work_done": "I changed the seal"}
    /submit_requested_information {"parts": "Seal 12 mm"}

These four put a card into the chat. The words must be in a message of the technician, as with the
real agent: the order itself is one.
"""

import json
from collections.abc import Generator, Mapping
from typing import Any

from langchain_core.messages import ToolMessage

from app.ai.agents.admin import ADMIN
from app.ai.agents.customer import CUSTOMER
from app.ai.agents.technician import TECHNICIAN
from app.ai.ports import ChatModels, TokenLimits
from app.ai.services.responder import AgentResponder
from app.application.complaints.read import ListOwnAssets
from app.application.conversations.run_ports import Output, Question, RunDirectory
from app.application.conversations.stand_in import StandInResponder
from app.application.knowledge.retrieval import KnowledgeRetrieval
from app.application.paging import Page
from app.application.ports import UnitOfWorkFactory
from app.application.setup.read import ListAssets, ListTechnicians
from app.application.setup.views import AssetFilter, TechnicianFilter
from app.domain.organizations.enums import Role
from devtools.fake_model import Call, FakeChatModel

# What the text after the name is for.
_TEXT_FOR = {
    "cancel_complaint": "reason",
    "reopen_complaint": "reason",
    "submit_requested_information": "answer",
    "add_complaint_note": "text",
    "create_complaint": "description",
    "search_customer_knowledge": "query",
}
_ADMIN_TEXT_FOR: Mapping[str, str | None] = {
    tool.name: "reason" if tool.name == "release_technician" else None for tool in ADMIN.tools
}
_TECHNICIAN_TEXT_FOR: Mapping[str, str | None] = {
    **{tool.name: None for tool in TECHNICIAN.tools},
    "get_work_order_details": "job",
    "search_technical_knowledge": "query",
    "record_technician_observation": "text",
    "record_parts_used": "text",
    "report_blocker": "text",
    "submit_completion_details": "fixed_words",
    "submit_requested_information": "work_done",
}
_TEXTS: Mapping[Role, Mapping[str, str | None]] = {
    Role.CUSTOMER: _TEXT_FOR,
    Role.ADMIN: _ADMIN_TEXT_FOR,
    Role.TECHNICIAN: _TECHNICIAN_TEXT_FOR,
}
_NO_LIMITS = TokenLimits(per_day=10**9, per_person_per_day=10**9)
# What a tool that reads has found is said as it is, but not all of it.
_SHOWN = 3000
_SAY_WHAT_WAS_FOUND = "(what the tool has found)"
_HAS_A_CARD = "button_that_the_technician_must_press"
_READ_THE_CARD = "I have tried it. If there is a card in this chat, please read it and decide."


def read_order(text: str, role: Role = Role.CUSTOMER) -> Call | None:
    name, _, rest = text.strip().partition(" ")
    texts = _TEXTS[role]
    if not name.startswith("/") or name[1:] not in texts:
        return None
    argument, rest = texts[name[1:]], rest.strip()
    if rest.startswith("{") or not rest:
        return Call(name[1:], rest or "{}")
    if argument is None:
        return None
    arguments: dict[str, object] = {argument: rest}
    if name == "/report_blocker":
        arguments["reason"] = "other"
    if argument == "fixed_words":
        arguments["fixed"] = True
    return Call(name[1:], json.dumps(arguments))


def with_names(open_unit_of_work: UnitOfWorkFactory, question: Question, order: Call) -> Call:
    """An admin writes the name of a technician and the number of the equipment, not their IDs."""
    try:
        arguments: dict[str, Any] = json.loads(order.arguments)
    except json.JSONDecodeError:
        return order
    actor = question.actor
    name = arguments.pop("technician", None)
    if name is not None:
        page = Page(limit=1, text=str(name))
        found = ListTechnicians(open_unit_of_work).execute(actor, page, TechnicianFilter())
        arguments["technician_id"] = str(found[0].id) if found else str(name)
    number = arguments.pop("equipment", None)
    if number is not None:
        page = Page(limit=1, text=str(number))
        assets = ListAssets(open_unit_of_work).execute(actor, page, AssetFilter())
        arguments["asset_id"] = str(assets[0].id) if assets else str(number)
    return Call(order.name, json.dumps(arguments))


class _SaysWhatWasFound(FakeChatModel):
    """Answers with the result of the last tool, instead of a text that was written down."""

    def _stream(self, messages: Any, *arguments: Any, **options: Any) -> Any:
        if self.turns and self.turns[0] == [_SAY_WHAT_WAS_FOUND]:
            results = [one.text for one in messages if isinstance(one, ToolMessage)]
            found = results[-1][:_SHOWN] if results else "Nothing was found."
            # What is on a technician's card is not said a second time.
            self.turns[0] = [_READ_THE_CARD if _HAS_A_CARD in found else found]
        return super()._stream(messages, *arguments, **options)


def with_equipment(open_unit_of_work: UnitOfWorkFactory, question: Question, order: Call) -> Call:
    """A person writes the number of the equipment, and not its ID."""
    if order.name != "create_complaint":
        return order
    try:
        arguments = json.loads(order.arguments)
    except json.JSONDecodeError:
        return order
    number = arguments.pop("equipment", None)
    if number is not None:
        found = ListOwnAssets(open_unit_of_work).execute(question.actor, text=str(number), limit=1)
        arguments["asset_id"] = str(found[0].id) if found else str(number)
    elif question.conversation.asset_id is None:
        arguments.setdefault("not_in_the_list", True)
    return Call(order.name, json.dumps(arguments))


_CARD_TOOLS = frozenset(
    {
        "record_review_decision",
        "record_assignment_decision",
        "release_technician",
        "change_complaint",
    }
)


class RehearsedResponder:
    """Implements ``Responder``."""

    name = "rehearsal"
    roles = frozenset(Role)

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        directory: RunDirectory,
        knowledge: KnowledgeRetrieval,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._knowledge = knowledge
        self._directory = directory
        self._stand_in = StandInResponder(open_unit_of_work)

    def answer(self, question: Question) -> Generator[Output]:
        role = question.conversation.role
        order = read_order(question.text, role)
        if order is None:
            yield from self._stand_in.answer(question)
            return
        said = [_READ_THE_CARD]
        if role is Role.ADMIN:
            order = with_names(self._open_unit_of_work, question, order)
            if order.name not in _CARD_TOOLS:
                said = [_SAY_WHAT_WAS_FOUND]
        elif role is Role.TECHNICIAN or order.name == "search_customer_knowledge":
            said = [_SAY_WHAT_WAS_FOUND]
        else:
            order = with_equipment(self._open_unit_of_work, question, order)
        # Made for one answer, because it has a script and not a mind.
        model = _SaysWhatWasFound(turns=[[order], said])
        agent = AgentResponder(
            self._open_unit_of_work,
            self._directory,
            ChatModels(main=model, is_unavailable=lambda _: False),
            [CUSTOMER, ADMIN, TECHNICIAN],
            _NO_LIMITS,
            knowledge=self._knowledge,
        )
        yield from agent.answer(question)
