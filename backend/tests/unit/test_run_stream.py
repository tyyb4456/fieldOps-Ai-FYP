"""The form of the stream, without a database (Doc 09 §9)."""

import asyncio
from collections.abc import Sequence

import pytest

from app.api.v1.conversations import stream
from app.api.v1.conversations.stream import PAYLOADS, STREAM_RESPONSE, follow
from app.application.conversations.run_ports import RunEvent
from app.application.conversations.runs import RunEvents
from app.domain.conversations.enums import RunEventType


def _page(*events: tuple[int, str], ended: bool = False) -> RunEvents:
    return RunEvents(
        events=[
            RunEvent(sequence=number, type=RunEventType.TEXT_DELTA, payload={"delta": text})
            for number, text in events
        ],
        ended=ended,
    )


def _collect(pages: Sequence[RunEvents], after: int = 0) -> tuple[list[str], list[int]]:
    """What is sent, and from which numbers it was asked for."""
    left, asked = list(pages[1:]), []

    def read(number: int) -> RunEvents:
        asked.append(number)
        return left.pop(0)

    async def run() -> list[str]:
        return [chunk.decode() async for chunk in follow(read, pages[0], after)]

    return asyncio.run(run()), asked


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stream, "LOOK_EVERY_S", 0.01)


def test_one_block_for_each_event_and_it_continues_after_the_last() -> None:
    sent, asked = _collect([_page((3, "a\n\nb")), _page(), _page((4, "é"), ended=True)], after=2)

    assert sent == [
        'event: text_delta\ndata: {"delta": "a\\n\\nb"}\nid: 3\n\n',
        'event: text_delta\ndata: {"delta": "\\u00e9"}\nid: 4\n\n',
    ]
    assert asked == [3, 3]


def test_nothing_new_keeps_the_position() -> None:
    assert _collect([_page(), _page(ended=True)], after=7) == ([], [7])


def test_a_silent_stream_sends_a_sign_of_life(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stream, "PING_AFTER_S", 0.02)
    sent, _ = _collect([_page()] * 4 + [_page((1, "a"), ended=True)])
    assert ": ping\n\n" in sent
    assert sent[-1].startswith("event: text_delta")


def test_the_contract_describes_every_event_that_exists_today() -> None:
    schema = STREAM_RESPONSE[200]["content"]["text/event-stream"]["schema"]
    assert set(schema["properties"]) == {type_.value for type_ in PAYLOADS}
    # No link to something that the document does not have.
    assert "$ref" not in str(schema)
