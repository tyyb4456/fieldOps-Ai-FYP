"""A stand-in for the email provider, on this computer. No proof ever talks to the real one.

It runs in the process of the test, and the workers reach it over HTTP through the app's own
``ResendClient``. Like the provider, it sends one email for each ``Idempotency-Key``.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx


class PostOffice:
    def __init__(self) -> None:
        # Every request, also a repeated one, and every email that went out: by its key.
        self.asked: list[str] = []
        self.delivered: dict[str, dict[str, Any]] = {}
        # The next email goes out, but nobody hears of it before the caller gives up.
        self.keep_silent_once = False
        self._quiet = threading.Event()
        self._port = 0
        self._server: ThreadingHTTPServer | None = None
        self.open()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    def open(self) -> None:
        """Again on the same port, so the workers find it."""
        self._server = ThreadingHTTPServer(("127.0.0.1", self._port), self._handler())
        self._port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        """From now on, nobody can connect."""
        self._quiet.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        office = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                key = self.headers["Idempotency-Key"]
                office.asked.append(key)
                if office.delivered.setdefault(key, body) != body:
                    self._answer(409, {"name": "invalid_idempotent_request"})
                    return
                if office.keep_silent_once:
                    office.keep_silent_once = False
                    office._quiet.wait(60)
                    return
                self._answer(200, {"id": f"email-{len(office.delivered)}"})

            def _answer(self, status: int, body: dict[str, str]) -> None:
                content = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, format: str, *args: Any) -> None:
                """Not between the lines of pytest."""

        return Handler


class Detour(httpx.BaseTransport):
    """Every request of a worker goes to the post office of the test, never to the internet."""

    def __init__(self, url: str) -> None:
        self._url = httpx.URL(url)
        self._transport = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.url = request.url.copy_with(
            scheme=self._url.scheme, host=self._url.host, port=self._url.port
        )
        return self._transport.handle_request(request)
