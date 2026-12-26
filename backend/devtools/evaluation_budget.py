"""What the evaluation may use, and the list of everything that it has used.

The real number of tokens is known only after a call. So the most that a call can use is reserved
and saved before it is sent, and a call without enough room is never sent. Afterwards the real
number takes its place. When nobody answers, or the program stops in the middle, the reserved
number stays: rather too many than too few.

The list is in Git (``evaluation_runs.json``), with the answers. Everything in it is made up.
"""

import json
import os
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, override

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage, message_to_dict
from langchain_core.outputs import ChatGeneration, LLMResult

from app.application.conversations.run_ports import AnswerError
from app.domain.conversations.enums import RunError

LIST = Path(__file__).with_name("evaluation_runs.json")
# The Admin Agent has its own list, so neither changes the other's results or limits.
ADMIN_LIST = Path(__file__).with_name("evaluation_admin_runs.json")
# And so has the Technician Agent.
TECHNICIAN_LIST = Path(__file__).with_name("evaluation_technician_runs.json")
# The three agents that search in documents, together.
DOCUMENT_LIST = Path(__file__).with_name("evaluation_document_runs.json")
ONE_DAY = timedelta(hours=24)


@dataclass(frozen=True, slots=True, kw_only=True)
class Allowed:
    """What the owner has allowed. Only they can change it, and not an option of the command."""

    calls: int
    tokens: int
    # In any 24 hours, so also on one day, whatever the time zone is.
    tokens_in_a_day: int
    not_before: date


# For Phase 6, Part E. The first day was 2026-12-18, because Part D had used the free tokens of the
# day before. On 2026-12-17 the owner changed the account and allowed that day too, and
# then 1,000,000 tokens a day and not 400,000. With one more account, only the total is left.
PART_E = Allowed(
    calls=250, tokens=1_200_000, tokens_in_a_day=1_200_000, not_before=date(2026, 12, 17)
)

# For Phase 8, Part D: proposed on 2026-12-22, before any real run, for one whole pass of the
# Admin Agent's 72 tries (about 185 calls) and a repetition of what fails. The owner decides when
# and with which model, and can change these.
PHASE_8 = Allowed(
    calls=300,
    tokens=3_000_000,
    tokens_in_a_day=3_000_000,
    not_before=date(2026, 12, 22),
)

# For Phase 9, Part D: proposed on 2026-12-24, before any real run, and the owner has not allowed it
# yet. One whole pass of the Technician Agent has 181 tries with 201 messages. The Customer Agent
# needed 184 calls for 146 messages (1.3 for each), but a technician's answer often saves something
# or prepares a card first, so 2.2 are expected: about 440 calls. Its rules and tools are 20,600
# bytes and the Customer Agent's 15,000, with 6,400 tokens for a call: about 9,000 are expected, so
# 4,000,000 tokens. The rest, about a half, is for what has to be asked again.
PHASE_9 = Allowed(
    calls=650,
    tokens=6_000_000,
    tokens_in_a_day=6_000_000,
    not_before=date(2026, 12, 24),
)

# For Phase 10, Part F: accepted by the owner on 2026-12-26, for a free model of xKiro. One pass has
# 90 tries, for which about 280 calls and 2,200,000 tokens are expected, and 80 short calls that
# only write a search. The rest is for what has to be asked again. xKiro stops earlier on its own,
# after its free tokens of the day. The owner raised the tokens of a day from 1,000,000 on the same
# day; the whole did not change.
PHASE_10 = Allowed(
    calls=500,
    tokens=4_500_000,
    tokens_in_a_day=3_000_000,
    not_before=date(2026, 12, 26),
)

# No text has more tokens than bytes. xKiro adds about 1,300 tokens of its own to each call, so
# this is more than twice of it. The answer has a limit too (``_MAX_OUTPUT_TOKENS``).
_OF_THE_PROVIDER = 3000
_ANSWER = 2000


def most_tokens(messages: list[BaseMessage], size_of_tools: int) -> int:
    said = sum(
        len(json.dumps(message_to_dict(message), ensure_ascii=False, default=str).encode())
        for message in messages
    )
    return said + size_of_tools + _OF_THE_PROVIDER + _ANSWER


class BudgetUsedUpError(AnswerError):
    """The call was not sent."""

    def __init__(self, reason: str) -> None:
        super().__init__(RunError.ASSISTANT_UNAVAILABLE)
        self.reason = reason


@dataclass
class Budget:
    """One run of the evaluation. Make it with ``open_budget``."""

    path: Path
    allowed: Allowed
    run: dict[str, Any]
    earlier: list[dict[str, Any]]
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    # Why no other call may be sent.
    closed: str | None = None
    # A call was wanted and not sent.
    refused: bool = False
    _reserved: bool = False

    @property
    def calls(self) -> int:
        return len(self.run["calls"])

    @property
    def tokens(self) -> int:
        return sum(tokens for _, tokens in self.run["calls"])

    def _used(self) -> list[tuple[datetime, int]]:
        return [
            (datetime.fromisoformat(at), tokens)
            for run in (*self.earlier, self.run)
            for at, tokens in run["calls"]
        ]

    def left(self) -> tuple[int, int]:
        """Calls and tokens, for now."""
        used, now = self._used(), self.clock()
        today = sum(tokens for at, tokens in used if now - at < ONE_DAY)
        return (
            self.allowed.calls - len(used),
            min(
                self.allowed.tokens - sum(tokens for _, tokens in used),
                self.allowed.tokens_in_a_day - today,
            ),
        )

    def reserve(self, tokens: int) -> None:
        """Before a call is sent. Raises when there is not enough room for the most it can use."""
        calls_left, tokens_left = self.left()
        if self.closed is None:
            if self.clock().date() < self.allowed.not_before:
                self.closed = f"no real calls before {self.allowed.not_before}"
            elif calls_left < 1:
                self.closed = "all allowed calls are used"
            elif tokens_left < tokens:
                self.closed = f"{tokens_left:,} tokens are left, and a call can need {tokens:,}"
        if self.closed is not None:
            self.refused = True
            raise BudgetUsedUpError(self.closed)
        self.run["calls"].append([self.clock().isoformat(timespec="seconds"), tokens])
        self._reserved = True
        self.save()

    def settle(self, tokens: int) -> None:
        """The call has ended, and this is what it has used. Nothing known: the reserve stays."""
        if not self._reserved:
            raise RuntimeError("no call was reserved")
        self._reserved = False
        if not tokens:
            return
        last = self.run["calls"][-1]
        if tokens > last[1]:
            # Then the reserve says too little, and the limits are not safe any more.
            self.closed = (
                f"a call has used {tokens:,} tokens, but at most {last[1]:,} were expected"
            )
        last[1] = tokens
        self.save()

    def save(self) -> None:
        """At once as a whole file, so that it is never half written."""
        new = self.path.with_suffix(".new")
        runs = [*self.earlier, self.run]
        new.write_text(json.dumps(runs, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        _put_in_place(new, self.path)


def _put_in_place(new: Path, path: Path, *, tries: int = 50) -> None:
    """Windows refuses this while another program reads the old file, such as a virus scanner."""
    for left in reversed(range(tries)):
        try:
            os.replace(new, path)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(0.1)


def read_runs(path: Path) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = (
        json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    )
    return runs


@contextmanager
def open_budget(
    path: Path, allowed: Allowed, *, clock: Callable[[], datetime] | None = None, **about: object
) -> Generator[Budget]:
    """Only one at a time: two would not know what the other one uses."""
    lock = path.with_suffix(".lock")
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
    except FileExistsError:
        raise SystemExit(
            f"Another evaluation runs, or one was stopped hard. If none runs, delete {lock}."
        ) from None
    try:
        clock = clock or (lambda: datetime.now(UTC))
        run = {"started_at": clock().isoformat(timespec="seconds"), **about}
        yield Budget(path, allowed, run | {"calls": [], "results": []}, read_runs(path), clock)
    finally:
        lock.unlink()


class Gate(BaseCallbackHandler):
    """Stands in front of the model: every call must pass here, whoever makes it."""

    raise_error = True

    def __init__(self, budget: Budget, size_of_tools: int) -> None:
        self._budget = budget
        self._size_of_tools = size_of_tools

    @override
    def on_chat_model_start(
        self, serialized: dict[str, Any], messages: list[list[BaseMessage]], **_: Any
    ) -> None:
        self._budget.reserve(sum(most_tokens(one, self._size_of_tools) for one in messages))

    @override
    def on_llm_end(self, response: LLMResult, **_: Any) -> None:
        reply = response.generations[0][0]
        message = reply.message if isinstance(reply, ChatGeneration) else None
        usage = message.usage_metadata if isinstance(message, AIMessage) else None
        self._budget.settle(0 if usage is None else usage["input_tokens"] + usage["output_tokens"])

    @override
    def on_llm_error(self, error: BaseException, **_: Any) -> None:
        self._budget.settle(0)
