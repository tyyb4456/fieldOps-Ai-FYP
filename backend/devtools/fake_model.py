"""A chat model that says what a test wrote down. It needs no key and no network."""

from collections.abc import Callable, Iterator, Sequence
from typing import Any, override

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.messages.tool import tool_call_chunk
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field


class Call:
    """The model wants to use a tool. ``arguments`` is JSON, as a provider sends it."""

    def __init__(self, name: str, arguments: str = "{}") -> None:
        self.name = name
        self.arguments = arguments


# A text is said word by word, an error is raised, and a function is called, for example to wait.
Piece = str | Call | Exception | Callable[[], object]


class FakeChatModel(BaseChatModel):
    # One item for each time that the model is asked.
    turns: list[Sequence[Piece]] = Field(default_factory=list)
    # What it was told, in this order.
    heard: list[list[BaseMessage]] = Field(default_factory=list)
    # The tools that it was offered.
    offered: list[str] = Field(default_factory=list)
    # Whether it may use them, each time that it is asked. None: as it likes.
    choices: list[object] = Field(default_factory=list)
    model_name: str = "fake"
    tokens: tuple[int, int] = (100, 10)
    finish_reason: str = "stop"

    @property
    @override
    def _llm_type(self) -> str:
        return "fake"

    @override
    def bind_tools(self, tools: Sequence[Any], **options: Any) -> Runnable[Any, Any]:
        self.offered[:] = [tool.name for tool in tools]
        self.choices.append(options.get("tool_choice"))
        return self

    @override
    def _generate(self, *_: Any, **__: Any) -> ChatResult:
        raise NotImplementedError("answers are always streamed")

    @override
    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **_: Any,
    ) -> Iterator[ChatGenerationChunk]:
        self.heard.append(list(messages))
        turn = self.turns.pop(0)
        calls = 0

        def send(message: AIMessageChunk) -> ChatGenerationChunk:
            chunk = ChatGenerationChunk(message=message)
            if run_manager is not None:
                run_manager.on_llm_new_token(message.text, chunk=chunk)
            return chunk

        for piece in turn:
            if isinstance(piece, Exception):
                raise piece
            if isinstance(piece, str):
                for word in piece.split(" "):
                    space = "" if piece.startswith(word) else " "
                    yield send(AIMessageChunk(content=space + word))
            elif isinstance(piece, Call):
                calls += 1
                part = tool_call_chunk(
                    name=piece.name,
                    args=piece.arguments,
                    id=f"{len(self.heard)}-{calls}",
                    index=calls - 1,
                )
                yield send(AIMessageChunk(content="", tool_call_chunks=[part]))
            else:
                piece()
                yield send(AIMessageChunk(content=""))
        read, written = self.tokens
        yield send(
            AIMessageChunk(
                content="",
                usage_metadata={
                    "input_tokens": read,
                    "output_tokens": written,
                    "total_tokens": read + written,
                },
                response_metadata={
                    "finish_reason": self.finish_reason,
                    "model_name": self.model_name,
                },
            )
        )
