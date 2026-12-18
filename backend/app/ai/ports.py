"""What an agent needs from outside."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel


@dataclass(frozen=True, slots=True, kw_only=True)
class ChatModels:
    main: BaseChatModel
    # Takes over when the main one cannot be reached.
    reserve: BaseChatModel | None = None
    # Says whether an error means that the provider does not work now: no connection, a wrong
    # key, a limit. Everything else is a fault of ours.
    is_unavailable: Callable[[Exception], bool]
    # Repairs what the provider has done to the arguments of a tool, before they are checked.
    repair: Callable[[Mapping[str, object]], dict[str, object]] = dict
    # How a line begins when the provider sends its own error as if the model had said it.
    error_as_answer: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TokenLimits:
    """For one day in UTC. Answers that are being written are not counted yet, so a limit can be
    passed by a little."""

    per_day: int
    per_person_per_day: int
