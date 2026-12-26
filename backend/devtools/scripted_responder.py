"""Answers with what a test wrote down, so a test can also wait, fail, or stop in the middle."""

from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field

from app.application.conversations.run_ports import (
    ModelCalled,
    Output,
    Question,
    Sources,
    TextPiece,
    ToolEnded,
    ToolStarted,
)
from app.domain.organizations.enums import Role

# A text is said, an output is passed on, an error is raised, and a function is called, for
# example to wait for something.
Step = str | Output | Exception | Callable[[], object]


def tool(name: str, *, call_id: str = "1", end: ToolEnded | None = None) -> Sequence[Step]:
    """A tool that works, or that ends as ``end`` says."""
    return ToolStarted(call_id, name), end or ToolEnded(call_id)


@dataclass
class ScriptedResponder:
    """Implements ``Responder``."""

    # For every message that has no script of its own.
    script: Sequence[Step] = ("Hello ", "there.")
    by_message: dict[str, Sequence[Step]] = field(default_factory=dict)
    # What it was asked, in this order.
    questions: list[Question] = field(default_factory=list)
    # How many answers were closed, also the ones that nobody needed any more.
    closed: int = 0
    name: str = "scripted"
    roles: frozenset[Role] = frozenset(Role)

    def answer(self, question: Question) -> Generator[Output]:
        self.questions.append(question)
        try:
            for step in self.by_message.get(question.text, self.script):
                if isinstance(step, str):
                    yield TextPiece(step)
                elif isinstance(step, Exception):
                    raise step
                elif isinstance(step, TextPiece | Sources | ToolStarted | ToolEnded | ModelCalled):
                    yield step
                else:
                    step()
        finally:
            self.closed += 1
