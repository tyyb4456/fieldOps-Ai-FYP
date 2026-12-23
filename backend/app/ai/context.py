"""What belongs to one answer. The model never sees it and cannot change it."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, override

from langchain_core.callbacks import BaseCallbackHandler

from app.ai.investigation.search import EvidenceRegister
from app.application.conversations.run_ports import AnswerError, Question
from app.application.knowledge.retrieval import KnowledgeRetrieval, StubKnowledgeRetrieval
from app.application.ports import UnitOfWorkFactory
from app.domain.conversations.enums import RunError


class StoppedError(Exception):
    """Nobody needs the rest of this answer."""


@dataclass(slots=True, kw_only=True)
class Watch:
    """Says whether the work on an answer may go on."""

    deadline: float
    clock: Callable[[], float] = time.monotonic
    stopped: threading.Event = field(default_factory=threading.Event)
    # The model that works now has said something already.
    has_spoken: bool = False

    def check(self) -> None:
        if self.stopped.is_set():
            raise StoppedError()
        if self.clock() >= self.deadline:
            raise AnswerError(RunError.ANSWER_TOO_LONG)


@dataclass(frozen=True, slots=True, kw_only=True)
class AnswerContext:
    """Tools take the person and their rights from here, never from the model."""

    question: Question
    open_unit_of_work: UnitOfWorkFactory
    watch: Watch
    knowledge: KnowledgeRetrieval = field(default_factory=StubKnowledgeRetrieval)
    # What the searches of this answer have returned.
    evidence: EvidenceRegister = field(default_factory=EvidenceRegister)


class WatchModel(BaseCallbackHandler):
    """Looks at every piece that a model sends, also those without text."""

    raise_error = True

    def __init__(self, watch: Watch) -> None:
        self._watch = watch

    @override
    def on_llm_new_token(self, token: Any, **_: Any) -> None:
        self._watch.check()
        if token:
            self._watch.has_spoken = True
