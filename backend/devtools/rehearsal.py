"""The stand-in, with which people can also try the actions of the Customer Agent without a model.

A customer writes the name of a tool and the text for it:

    /cancel_complaint We bought a new one.
    /reopen_complaint It leaks again.
    /submit_requested_information Room 204.
    /submit_requested_information {"fixed": false, "answer": "It still leaks."}
    /add_complaint_note It is louder now.

Then the real agent works with a model that says exactly this. So the tools, the cards, and the
rights are the real ones, and only the model is not. Every other message gets the stand-in.
"""

import json
from collections.abc import Generator

from app.ai.agents.customer import CUSTOMER
from app.ai.ports import ChatModels, TokenLimits
from app.ai.services.responder import AgentResponder
from app.application.conversations.run_ports import Output, Question, RunDirectory
from app.application.conversations.stand_in import StandInResponder
from app.application.ports import UnitOfWorkFactory
from app.domain.organizations.enums import Role
from devtools.fake_model import Call, FakeChatModel

# What the text after the name is for.
_TEXT_FOR = {
    "cancel_complaint": "reason",
    "reopen_complaint": "reason",
    "submit_requested_information": "answer",
    "add_complaint_note": "text",
}
_NO_LIMITS = TokenLimits(per_day=10**9, per_person_per_day=10**9)


def read_order(text: str) -> Call | None:
    name, _, rest = text.strip().partition(" ")
    argument = _TEXT_FOR.get(name.removeprefix("/"))
    if not name.startswith("/") or argument is None:
        return None
    rest = rest.strip()
    return Call(name[1:], rest if rest.startswith("{") else json.dumps({argument: rest}))


class RehearsedResponder:
    """Implements ``Responder``."""

    name = "rehearsal"
    roles = frozenset(Role)

    def __init__(self, open_unit_of_work: UnitOfWorkFactory, directory: RunDirectory) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._directory = directory
        self._stand_in = StandInResponder(open_unit_of_work)

    def answer(self, question: Question) -> Generator[Output]:
        order = read_order(question.text) if question.conversation.role is Role.CUSTOMER else None
        if order is None:
            yield from self._stand_in.answer(question)
            return
        # Made for one answer, because it has a script and not a mind.
        model = FakeChatModel(
            turns=[
                [order],
                ["I have tried it. If there is a card in this chat, please read it and decide."],
            ]
        )
        agent = AgentResponder(
            self._open_unit_of_work,
            self._directory,
            ChatModels(main=model, is_unavailable=lambda _: False),
            [CUSTOMER],
            _NO_LIMITS,
        )
        yield from agent.answer(question)
