"""Working on one run: what the responder says is saved, and the stream reads it from there."""

import logging
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import replace
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.ending import end_run
from app.application.conversations.run_ports import (
    AnswerError,
    ModelCalled,
    Question,
    Responder,
    Sources,
    StartedRun,
    TextPiece,
    ToolEnded,
    ToolStarted,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.types import ActionSource
from app.domain.conversations.enums import RunError, RunEventType, RunOutcome

logger = logging.getLogger(__name__)

# Text is saved at most this often. The stream looks about as often.
SAVE_EVERY_S = 0.2
# How many earlier messages the one who answers gets, cards included (ADR 0010, decision 3).
EARLIER_MESSAGES = 20


class _EndedByOthersError(Exception):
    """Stopped by the person, or too late. Everything is saved already."""


class _Writer:
    """Saves the pieces of one answer, each in a short transaction."""

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        actor: ActorContext,
        run_id: UUID,
        answer_id: UUID,
        clock: Callable[[], float],
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._actor = actor
        self._run_id = run_id
        self._answer_id = answer_id
        self._clock = clock
        self._waiting = ""
        # The first piece is saved at once, so the person sees quickly that something happens.
        self._next_save = 0.0
        self._tools: dict[str, UUID] = {}
        self.has_text = False
        self.model_calls = self.input_tokens = self.output_tokens = 0

    def _save(
        self,
        uow: UnitOfWork,
        type_: RunEventType,
        payload: Mapping[str, object],
    ) -> None:
        if not uow.runs.append(self._run_id, type_, payload):
            raise _EndedByOthersError()

    def text(self, piece: str) -> None:
        # The database refuses zero characters.
        self._waiting += piece.replace("\x00", "")
        if self._clock() >= self._next_save:
            self.flush()

    def flush(self) -> None:
        if not self._waiting:
            return
        with self._open_unit_of_work(self._actor) as uow:
            self._save(
                uow,
                RunEventType.TEXT_DELTA,
                {"message_id": str(self._answer_id), "delta": self._waiting},
            )
            uow.commit()
        self.has_text = self.has_text or not self._waiting.isspace()
        self._waiting = ""
        self._next_save = self._clock() + SAVE_EVERY_S

    def sources(self, named: Sources) -> None:
        # After the text that they belong to.
        self.flush()
        with self._open_unit_of_work(self._actor) as uow:
            self._save(
                uow,
                RunEventType.SOURCES,
                {
                    "message_id": str(self._answer_id),
                    "sources": [one.as_json() for one in named.items],
                },
            )
            uow.commit()

    def tool_started(self, tool: ToolStarted) -> None:
        self.flush()
        with self._open_unit_of_work(self._actor) as uow:
            tool_id = uow.runs.start_tool(self._run_id, tool.name, tool.arguments)
            self._save(
                uow,
                RunEventType.TOOL_CALL_STARTED,
                {"tool_call_id": str(tool_id), "tool_name": tool.name},
            )
            uow.commit()
        self._tools[tool.call_id] = tool_id

    def tool_ended(self, tool: ToolEnded) -> None:
        self.flush()
        tool_id = self._tools.pop(tool.call_id)
        with self._open_unit_of_work(self._actor) as uow:
            uow.runs.end_tool(tool_id, tool.status, tool.error_code)
            self._save(
                uow,
                RunEventType.TOOL_RESULT,
                {"tool_call_id": str(tool_id), "status": tool.status.value},
            )
            uow.commit()

    def model_called(self, call: ModelCalled) -> None:
        self.model_calls += 1
        self.input_tokens += call.input_tokens
        self.output_tokens += call.output_tokens
        with self._open_unit_of_work(self._actor) as uow:
            uow.runs.count_model_call(self._run_id, call)
            uow.commit()


class AnswerMessage:
    """Called in the background, with the person's rights in the role of the conversation."""

    required_permission: ClassVar[Permission] = Permission.CONVERSATION_CREATE

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        responder: Responder,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._responder = responder
        self._clock = clock

    def execute(self, actor: ActorContext, run: StartedRun) -> None:
        """Never raises for a failing answer: the person sees it, and can try again."""
        actor.require(self.required_permission)
        error: RunError | None
        try:
            error = None if self._answer(actor, run) else RunError.ANSWER_FAILED
        except _EndedByOthersError:
            return
        except AnswerError as known:
            logger.warning("an answer ended early", extra={"error_code": known.error.value})
            error = known.error
        except Exception:
            logger.exception("an answer failed")
            error = RunError.ANSWER_FAILED
        with self._open_unit_of_work(actor) as uow:
            end_run(
                uow,
                run.conversation_id,
                run.run_id,
                RunOutcome.COMPLETED if error is None else RunOutcome.FAILED,
                error,
            )
            uow.commit()

    def _answer(self, actor: ActorContext, run: StartedRun) -> bool:
        with self._open_unit_of_work(actor) as uow:
            if not uow.runs.claim(run.run_id):
                raise _EndedByOthersError()
            conversation = uow.conversations.get(run.conversation_id)
            record = uow.runs.get(run.conversation_id, run.run_id)
            text = uow.conversations.message(run.conversation_id, record.user_message_id).content
            # Without what came after it: a first try that failed is no part of the question.
            earlier = uow.conversations.messages_before(
                run.conversation_id, record.user_message_id, limit=EARLIER_MESSAGES
            )
            uow.commit()
        writer = _Writer(
            self._open_unit_of_work, actor, run.run_id, record.answer_message_id, self._clock
        )
        outputs = self._responder.answer(
            Question(
                actor=replace(actor, source=ActionSource.AGENT_TOOL),
                conversation=conversation,
                text=text,
                earlier=earlier[::-1],
                run_id=run.run_id,
                message_id=record.user_message_id,
            )
        )
        # Closed at once when the run was ended by others, so it does not go on for nobody.
        try:
            with closing(outputs):
                for output in outputs:
                    if isinstance(output, TextPiece):
                        writer.text(output.text)
                    elif isinstance(output, Sources):
                        writer.sources(output)
                    elif isinstance(output, ToolStarted):
                        writer.tool_started(output)
                    elif isinstance(output, ToolEnded):
                        writer.tool_ended(output)
                    else:
                        writer.model_called(output)
        finally:
            if writer.model_calls:
                logger.info(
                    "a model was used",
                    extra={
                        "model_calls": writer.model_calls,
                        "input_tokens": writer.input_tokens,
                        "output_tokens": writer.output_tokens,
                    },
                )
        writer.flush()
        # An answer without a word is no answer.
        return writer.has_text
