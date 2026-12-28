"""Stands in for the server of ClamAV, and gives the answers that a test wants."""

import socketserver
import struct
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from app.infrastructure.clamav import ClamAvScanner, _encrypted, _over_the_limits

LIMIT = b"stream: Heuristics.Limits.Exceeded.MaxFileSize FOUND\0"
ENCRYPTED = b"stream: Heuristics.Encrypted.PDF FOUND\0"


class Script:
    """What the server does. The standard one is a good server that finds nothing."""

    def __init__(
        self,
        answer: bytes = b"stream: OK\0",
        *,
        signature_days: float = 0,
        version: bytes | None = None,
        # In the middle of the file.
        breaks_off: bool = False,
        seconds: float = 0,
        # As with the standard settings of ClamAV.
        limit: bytes = LIMIT,
        encrypted: bytes = ENCRYPTED,
        is_away: bool = False,
    ) -> None:
        made = datetime.now(UTC) - timedelta(days=signature_days)
        self.version = (
            version or f"ClamAV 1.5.5/28210/{made.strftime('%a %b %d %H:%M:%S %Y')}\0".encode()
        )
        self.answer = answer
        self.breaks_off = breaks_off
        self.seconds = seconds
        self.limit = limit
        self.encrypted = encrypted
        self.is_away = is_away
        self.commands: list[bytes] = []
        self.files: list[bytes] = []


BAD_ANSWERS = {
    "away": Script(is_away=True),
    "nothing": Script(b""),
    "only a part": Script(b"stream: OK"),
    "nonsense": Script(b"\xff\xfe\0"),
    "too long": Script(b"x" * 5000 + b"\0"),
    "ok and more": Script(b"stream: OK, or not\0"),
    "another ok": Script(b"/etc/passwd: OK\0"),
    "two answers": Script(b"stream: OK\0stream: x FOUND\0"),
    "error": Script(b"INSTREAM size limit exceeded. ERROR\0"),
    "over a limit": Script(LIMIT),
    "encrypted": Script(ENCRYPTED),
    "slow": Script(seconds=1.5),
    "breaks off": Script(breaks_off=True),
    "old signatures": Script(signature_days=8),
    "no signatures": Script(version=b"ClamAV 1.5.5\0"),
    "says ok over its limits": Script(limit=b"stream: OK\0"),
    "says ok about encrypted files": Script(encrypted=b"stream: OK\0"),
}


@contextmanager
def fake_clamav(script: Script | None = None) -> Iterator[ClamAvScanner]:
    does = script or Script()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            command = b""
            while not command.endswith(b"\0"):
                command += self.rfile.read(1)
            does.commands.append(command)
            if command == b"zVERSION\0":
                self.wfile.write(does.version)
                return
            content = b""
            while size := struct.unpack("!I", self.rfile.read(4))[0]:
                content += self.rfile.read(size)
                is_real = not any(one.startswith(content) for one in _TRIES)
                if does.breaks_off and is_real:
                    return
            if content in _TRIES:
                self.wfile.write(does.limit if content == _TRIES[0] else does.encrypted)
                return
            does.files.append(content)
            time.sleep(does.seconds)
            self.wfile.write(does.answer)

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True
        block_on_close = False

        def handle_error(self, request: object, client_address: object) -> None:
            """The scanner may leave early."""

    with Server(("127.0.0.1", 0), Handler) as server:
        port = server.server_address[1]
        if does.is_away:
            server.server_close()
        else:
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        try:
            yield ClamAvScanner("127.0.0.1", port, max_signature_days=7, seconds=1)
        finally:
            if not does.is_away:
                server.shutdown()


_TRIES = (_over_the_limits(), _encrypted())
