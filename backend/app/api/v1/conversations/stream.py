"""The stream of one answer as Server-Sent Events (Doc 09 §9).

The stream only reads what the run has saved. So it can break off and continue at any number,
and two tabs see the same. ``follow`` is the only asynchronous part: an open stream must not
occupy a thread while it waits (ADR 0003, ADR 0009).
"""

import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Mapping
from typing import Any, Literal, cast
from uuid import UUID

from fastapi import Response
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, format_sse_event
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.knowledge.sources import NamedSource
from app.application.context import ActorContext
from app.application.conversations.run_ports import RunEvent, StartedRun
from app.application.conversations.runs import ReadRunEvents, RunEvents
from app.application.knowledge.sources import Source
from app.application.ports import UnitOfWorkFactory
from app.domain.conversations.enums import (
    CardType,
    RunError,
    RunEventType,
    RunOutcome,
    ToolStatus,
)

LOOK_EVERY_S = 0.2
# A line that clients ignore, so that nothing on the way closes a silent connection.
PING_AFTER_S = 15.0


def _for_people(event: RunEvent) -> Mapping[str, object]:
    """Customers read this stream too, and the IDs of documents are not for them."""
    if event.type is not RunEventType.SOURCES:
        return event.payload
    saved = cast("list[dict[str, Any]]", event.payload["sources"])
    return {**event.payload, "sources": [Source.of(one).for_people() for one in saved]}


async def follow(
    read: Callable[[int], RunEvents], page: RunEvents, after: int
) -> AsyncGenerator[bytes]:
    """``page`` was read before the stream began, so an error there is still a normal answer."""
    silent_s = 0.0
    while True:
        for event in page.events:
            after = event.sequence
            silent_s = 0.0
            yield format_sse_event(
                event=event.type.value, data_str=json.dumps(_for_people(event)), id=str(after)
            )
        if page.ended:
            return
        if silent_s >= PING_AFTER_S:
            silent_s = 0.0
            yield format_sse_event(comment="ping")
        await asyncio.sleep(LOOK_EVERY_S)
        silent_s += LOOK_EVERY_S
        page = await run_in_threadpool(read, after)


def stream_run(
    open_unit_of_work: UnitOfWorkFactory, actor: ActorContext, run: StartedRun, *, after: int = 0
) -> EventSourceResponse:
    def read(number: int) -> RunEvents:
        return ReadRunEvents(open_unit_of_work).execute(
            actor, run.conversation_id, run.run_id, after=number
        )

    return EventSourceResponse(
        follow(read, read(after), after),
        # Proxies must pass each piece on at once.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- The contract -------------------------------------------------------------------------


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MessageStarted(_Payload):
    """Always the first one."""

    message_id: UUID = Field(description="The ID that the answer will have.")
    conversation_id: UUID
    run_id: UUID
    user_message_id: UUID


class TextDelta(_Payload):
    message_id: UUID
    delta: str = Field(description="Plain text. Add it to what came before.")


class SourcesNamed(_Payload):
    """What the text so far is based on, besides what was named before. The saved message says
    whether a source still counts and can be opened."""

    message_id: UUID
    sources: list[NamedSource] = Field(
        description="Empty: documents were found, and the answer names none of them."
    )


class ToolCallStarted(_Payload):
    tool_call_id: UUID
    tool_name: str


class ToolResult(_Payload):
    tool_call_id: UUID
    status: Literal[ToolStatus.SUCCEEDED, ToolStatus.FAILED]


class MessageCompleted(_Payload):
    """The last one, when the answer is complete or the person stopped it."""

    message_id: UUID
    finish_reason: Literal[RunOutcome.COMPLETED, RunOutcome.CANCELLED]


class CardPosted(_Payload):
    """A card was saved while the answer is being written. It is not a part of the answer."""

    message_id: UUID = Field(description="Load the new messages to see it.")
    card_type: CardType


class StreamError(_Payload):
    """The last one, when there is no complete answer. The text so far stays."""

    message_id: UUID
    code: RunError
    message: str = Field(description="Safe to show to a person.")


# The events that exist today. The others of Doc 09 §9 follow with the agents.
PAYLOADS: dict[RunEventType, type[_Payload]] = {
    RunEventType.MESSAGE_STARTED: MessageStarted,
    RunEventType.TEXT_DELTA: TextDelta,
    RunEventType.SOURCES: SourcesNamed,
    RunEventType.TOOL_CALL_STARTED: ToolCallStarted,
    RunEventType.TOOL_RESULT: ToolResult,
    RunEventType.CARD_POSTED: CardPosted,
    RunEventType.MESSAGE_COMPLETED: MessageCompleted,
    RunEventType.STREAM_ERROR: StreamError,
}


class EventStream(Response):
    """It has no media type here. Otherwise the errors of these routes would be shown as
    streams."""


def _schema(payload: type[_Payload]) -> dict[str, Any]:
    """Written out in place, because these are not bodies that FastAPI knows."""
    schema = payload.model_json_schema()
    definitions = schema.pop("$defs", {})
    for name, field in schema["properties"].items():
        if "$ref" in field:
            schema["properties"][name] = definitions[field["$ref"].rsplit("/", 1)[-1]]
        elif "$ref" in field.get("items", {}):
            field["items"] = definitions[field["items"]["$ref"].rsplit("/", 1)[-1]]
    return schema


STREAM_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Server-Sent Events. Each property here is the name of an event, with the"
        " JSON of its `data`. The `id` is the number of the event.",
        "content": {
            "text/event-stream": {
                "schema": {
                    "type": "object",
                    "properties": {
                        type_.value: _schema(payload) for type_, payload in PAYLOADS.items()
                    },
                    "required": [type_.value for type_ in PAYLOADS],
                }
            }
        },
    }
}
