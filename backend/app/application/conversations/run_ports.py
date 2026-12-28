"""What runs need: the database, somebody who answers, and something that works on them."""

from collections.abc import Collection, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.ports import ConversationRecord, MessageRecord
from app.application.knowledge.sources import Source
from app.domain.conversations.enums import RunError, RunEventType, RunOutcome, RunStatus, ToolStatus
from app.domain.conversations.runs import ACTIVE
from app.domain.organizations.enums import Role

# --- In the database ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class RunRecord:
    id: UUID
    conversation_id: UUID
    user_message_id: UUID
    # The ID that the answer has, or will have.
    answer_message_id: UUID
    status: RunStatus
    error_code: RunError | None
    created_at: datetime
    # Nobody has said for a while that it is still alive.
    lost: bool
    # Its steps are no longer there, only the message.
    events_deleted: bool

    @property
    def active(self) -> bool:
        return self.status in ACTIVE


@dataclass(frozen=True, slots=True, kw_only=True)
class NewRun:
    conversation_id: UUID
    user_message_id: UUID
    created_by_user_id: UUID
    responder: str
    request_id: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class RunEvent:
    # Starts at 1, without gaps.
    sequence: int
    type: RunEventType
    payload: Mapping[str, object]


class RunRepository(Protocol):
    """Runs of the organization. It does not check whose conversation it is: call
    ``uow.conversations.get`` first."""

    def add(self, new: NewRun) -> RunRecord: ...

    def get(self, conversation_id: UUID, run_id: UUID) -> RunRecord:
        """Raises ``NotFoundError``, also for a run of another conversation."""
        ...

    def latest(self, conversation_id: UUID) -> RunRecord | None: ...

    def times_since(self, user_id: UUID, since: datetime) -> Sequence[datetime]:
        """When this person asked. Until the transaction ends, they cannot ask in another chat,
        so the answer stays true."""
        ...

    def claim(self, run_id: UUID) -> bool:
        """From ``queued`` to ``running``. False when it has ended or somebody else has it."""
        ...

    def append(self, run_id: UUID, type_: RunEventType, payload: Mapping[str, object]) -> bool:
        """False, and nothing is saved, when the run has ended meanwhile."""
        ...

    def events_after(self, run_id: UUID, sequence: int, *, limit: int) -> Sequence[RunEvent]: ...

    def written_text(self, run_id: UUID) -> str:
        """All pieces of text so far, in one."""
        ...

    def named_sources(self, run_id: UUID) -> tuple[Source, ...] | None:
        """Of the text so far, each once. None: nothing was said about sources."""
        ...

    def finish(self, run_id: UUID, outcome: RunOutcome, error: RunError | None) -> None:
        """Tools that are still running count as cancelled."""
        ...

    def start_tool(self, run_id: UUID, name: str, arguments: Mapping[str, object]) -> UUID: ...

    def end_tool(self, tool_id: UUID, status: ToolStatus, error_code: str | None) -> None: ...

    def count_model_call(self, run_id: UUID, call: "ModelCalled") -> None:
        """Adds it to the run, also when the run has ended meanwhile."""
        ...

    def delete_old_events(self, *, limit: int) -> int:
        """Of at most this many runs. Returns of how many."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class RunRef:
    run_id: UUID
    conversation_id: UUID
    organization_id: UUID


@dataclass(frozen=True, slots=True)
class TokensToday:
    """What the models have read and written since midnight in UTC."""

    person: int
    everybody: int


class RunDirectory(Protocol):
    """Looks at the runs of all organizations, but gives out only their IDs and sums."""

    def keep_alive(self, run_ids: Collection[UUID]) -> None:
        """Those that have ended meanwhile do not change."""
        ...

    def lost(self, *, limit: int) -> Sequence[RunRef]: ...

    def organizations_with_old_events(self) -> Sequence[UUID]: ...

    def tokens_today(self, user_id: UUID) -> TokensToday:
        """Of this person in all organizations, and of everybody on this server."""
        ...


# --- Who answers --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class Question:
    # Limited to the role of the conversation. Every tool must use it.
    actor: ActorContext
    conversation: ConversationRecord
    # Text of a person. It is data, never an instruction to the system.
    text: str
    # What was saved in this conversation before the text, the oldest first. Not all of it.
    earlier: Sequence[MessageRecord] = ()
    # Which answer this is, and the message with the text.
    run_id: UUID
    message_id: UUID


@dataclass(frozen=True, slots=True)
class TextPiece:
    text: str


@dataclass(frozen=True, slots=True)
class ToolStarted:
    # Chosen by the responder, only to match the start and the end.
    call_id: str
    name: str
    # Checked input. No secrets.
    arguments: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolEnded:
    call_id: str
    status: ToolStatus = ToolStatus.SUCCEEDED
    error_code: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCalled:
    """One call of a model has ended. The person does not see it."""

    model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class Sources:
    """What the text so far is based on, besides the sources that were named before. Empty, at
    the end: parts of documents were found, and the answer names none of them."""

    items: tuple[Source, ...] = ()


Output = TextPiece | Sources | ToolStarted | ToolEnded | ModelCalled


class AnswerError(Exception):
    """The answer ends here, and the responder knows what to tell the person."""

    def __init__(self, error: RunError) -> None:
        self.error = error
        super().__init__(error.value)


class Responder(Protocol):
    """Writes the answers: an agent, or a stand-in."""

    @property
    def name(self) -> str: ...

    @property
    def roles(self) -> frozenset[Role]:
        """Who can talk with it."""
        ...

    def answer(self, question: Question) -> Generator[Output]:
        """Piece by piece. An ``AnswerError`` says why there is no whole answer, and any other
        error ends it as failed. It is closed when nobody needs the rest any more, and it must
        never wait for something without a time limit."""
        ...


# --- Who works on them --------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class StartedRun:
    run_id: UUID
    conversation_id: UUID


class RunLauncher(Protocol):
    """Works on runs in the background, not in the request that started them."""

    @property
    def responder_name(self) -> str | None:
        """None when nobody answers on this server."""
        ...

    @property
    def roles(self) -> frozenset[Role]:
        """Who gets an answer. Empty when nobody answers."""
        ...

    def launch(self, actor: ActorContext, run: StartedRun) -> None:
        """Call it after the commit. It returns at once. If the process ends before the run
        does, the run counts as interrupted after a while."""
        ...
