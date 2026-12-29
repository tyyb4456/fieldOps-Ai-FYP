"""Clerk and Resend for the tests of the package: a small server with HTTPS, in a container of its
own. It has their names in the networks of the test, so no program there can reach the real ones.

It needs only Python. What it was told is in /outside/told.jsonl, one line for each.
"""

import json
import ssl
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path("/outside")
LOCK = threading.Lock()
KNOWN: dict[str, str] = {}


def told(kind: str, key: str, what: object) -> str:
    """The same key twice is one email, as at Resend."""
    with LOCK:
        if key not in KNOWN:
            KNOWN[key] = f"{kind}_{len(KNOWN)}"
            with (HERE / "told.jsonl").open("a") as file:
                file.write(json.dumps({"kind": kind, "id": KNOWN[key], "what": what}) + "\n")
        return KNOWN[key]


class Handler(BaseHTTPRequestHandler):
    def _answer(self, body: object, status: int = 200) -> None:
        content = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        address = urllib.parse.urlsplit(self.path)
        if address.path == "/.well-known/jwks.json":
            self._answer(json.loads((HERE / "jwks.json").read_text()))
        elif address.path == "/v1/invitations":
            self._answer([])
        elif address.path.startswith("/v1/users/"):
            # Whoever signs in as "local_<email>" has this address.
            person = urllib.parse.unquote(address.path.rsplit("/", 1)[1])
            email = {
                "id": "email_1",
                "email_address": person.removeprefix("local_"),
                "verification": {"status": "verified"},
            }
            self._answer(
                {"id": person, "primary_email_address_id": "email_1", "email_addresses": [email]}
            )
        else:
            self._answer({}, 404)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/v1/invitations":
            key = json.dumps(body, sort_keys=True)
            self._answer({"id": told("invitation", key, body)})
        elif self.path == "/emails":
            self._answer({"id": told("email", self.headers["Idempotency-Key"], body)})
        else:
            self._answer({}, 404)

    def log_message(self, format: str, *args: object) -> None:
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 443), Handler)  # noqa: S104 - in a network of tests
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(HERE / "fullchain.pem", HERE / "privkey.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
