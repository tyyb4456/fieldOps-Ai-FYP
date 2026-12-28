"""Requests that wait for their turn (ADR 0016). Everything here is on one event loop."""

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi import FastAPI, UploadFile
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import register_error_handlers
from app.api.middleware.waiting_line import WaitingLineMiddleware


@dataclass
class Client:
    """One request, in pieces. So a test decides when the body is there."""

    path: str = "/x"
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    sent: list[Message] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.body: asyncio.Queue[Message] = asyncio.Queue()
        self.answered = asyncio.Event()

    def scope(self) -> Scope:
        return {
            "type": "http",
            "method": self.method,
            "path": self.path,
            "raw_path": self.path.encode(),
            "query_string": b"",
            "headers": [(name.encode(), one.encode()) for name, one in self.headers.items()],
        }

    async def send(self, message: Message) -> None:
        self.sent.append(message)
        if message["type"] == "http.response.start":
            self.answered.set()

    async def goes_through(self, app: ASGIApp) -> None:
        await app(self.scope(), self.body.get, self.send)

    @property
    def status(self) -> int:
        return int(self.sent[0]["status"])

    @property
    def text(self) -> str:
        return b"".join(one.get("body", b"") for one in self.sent).decode()


class Work:
    """The app behind the line. A request ends when the test says so."""

    def __init__(self) -> None:
        self.begun: list[str] = []
        self.may_end = asyncio.Event()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.begun.append(scope["path"])
        await self.may_end.wait()
        await PlainTextResponse("done")(scope, receive, send)


async def _all_have_tried() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


def _run(test: Coroutine[Any, Any, None]) -> None:
    asyncio.run(asyncio.wait_for(test, 10))


def test_so_many_at_once_and_the_others_in_their_order() -> None:
    async def test() -> None:
        work = Work()
        line = WaitingLineMiddleware(work, at_once=2)
        clients = [Client(f"/{number}") for number in range(5)]
        tasks = [asyncio.create_task(one.goes_through(line)) for one in clients]
        await _all_have_tried()
        assert work.begun == ["/0", "/1"]

        work.may_end.set()
        await asyncio.gather(*tasks)
        assert work.begun == ["/0", "/1", "/2", "/3", "/4"]
        assert {one.status for one in clients} == {200}

    _run(test())


def test_who_waits_too_long_is_told() -> None:
    async def test() -> None:
        work = Work()
        line = WaitingLineMiddleware(work, at_once=1, longest_wait_s=0.05)
        first, second = Client("/first"), Client("/second")
        busy = asyncio.create_task(first.goes_through(line))
        await _all_have_tried()

        await second.goes_through(line)

        assert second.status == 503
        assert '"code":"VERY_BUSY"' in second.text
        headers = dict(second.sent[0]["headers"])
        assert 3 <= int(headers[b"retry-after"]) <= 10
        assert work.begun == ["/first"]
        # It took no place from anybody.
        work.may_end.set()
        await busy
        third = Client("/third")
        await third.goes_through(line)
        assert third.status == 200

    _run(test())


def test_a_slow_upload_holds_nobody_up() -> None:
    async def test() -> None:
        app = FastAPI()

        @app.post("/photo")
        async def photo(file: UploadFile) -> int:
            return len(await file.read())

        @app.get("/page")
        async def page() -> str:
            return "a page"

        line = WaitingLineMiddleware(app, at_once=1, longest_wait_s=0.2)
        body = (
            b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.jpg"\r\n\r\n'
            b"12345\r\n--x--\r\n"
        )
        upload = Client(
            "/photo",
            "POST",
            {"content-type": "multipart/form-data; boundary=x", "content-length": str(len(body))},
        )
        slow = asyncio.create_task(upload.goes_through(line))
        await upload.body.put({"type": "http.request", "body": body[:20], "more_body": True})
        await _all_have_tried()

        for _ in range(3):
            other = Client("/page")
            await other.goes_through(line)
            assert other.status == 200

        await upload.body.put({"type": "http.request", "body": body[20:], "more_body": False})
        await slow
        assert (upload.status, upload.text) == (200, "5")

    _run(test())


@pytest.mark.parametrize("kind", ["json", "form"])
def test_a_body_that_arrives_when_the_line_is_too_long(kind: str) -> None:
    """The framework reads it inside of the app. It must not call it a body that is wrong."""

    async def test() -> None:
        app = FastAPI()
        saved: list[object] = []
        register_error_handlers(app)
        go_on = asyncio.Event()

        @app.get("/long")
        async def long() -> None:
            await go_on.wait()

        @app.post("/json")
        async def save(values: dict[str, int]) -> None:
            saved.append(values)

        @app.post("/form")
        async def upload(file: UploadFile) -> None:
            saved.append(file)

        line = WaitingLineMiddleware(app, at_once=1, longest_wait_s=0.05)
        busy = asyncio.create_task(Client("/long").goes_through(line))
        await _all_have_tried()
        form = b'--x\r\nContent-Disposition: form-data; name="file"; filename="a"\r\n\r\n1\r\n--x--'
        body = b'{"a": 1}' if kind == "json" else form
        headers = {
            "content-type": "application/json"
            if kind == "json"
            else "multipart/form-data; boundary=x",
            "content-length": str(len(body)),
        }
        client = Client(f"/{kind}", "POST", headers)
        await client.body.put({"type": "http.request", "body": body, "more_body": False})

        await client.goes_through(line)

        assert client.status == 503
        assert "VERY_BUSY" in client.text
        assert not saved
        go_on.set()
        await busy

    _run(test())


def test_an_open_stream_and_an_error_keep_no_place() -> None:
    async def test() -> None:
        end = asyncio.Event()

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["path"] == "/breaks":
                raise RuntimeError("a bug")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            if scope["path"] == "/stream":
                await end.wait()
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        line = WaitingLineMiddleware(app, at_once=1, longest_wait_s=0.05)
        stream = Client("/stream")
        open_ = asyncio.create_task(stream.goes_through(line))
        await stream.answered.wait()
        with pytest.raises(RuntimeError):
            await Client("/breaks").goes_through(line)
        other = Client("/page")
        await other.goes_through(line)
        assert other.status == 200
        end.set()
        await open_
        # The stream gave its place back once, and not again at its end.
        assert line._line._value == 1

    _run(test())


def test_the_health_check_never_waits() -> None:
    async def test() -> None:
        work = Work()
        line = WaitingLineMiddleware(work, at_once=1, longest_wait_s=0.05)
        tasks = [asyncio.create_task(Client("/page").goes_through(line))]
        await _all_have_tried()
        tasks.append(asyncio.create_task(Client("/health/live").goes_through(line)))
        await _all_have_tried()
        assert work.begun == ["/page", "/health/live"]
        work.may_end.set()
        await asyncio.gather(*tasks)

    _run(test())
