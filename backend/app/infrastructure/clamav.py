"""ClamAV, a virus scanner for servers, in a container of its own (ADR 0016).

It is asked over a socket: https://docs.clamav.net/manual/Usage/Scanning.html#clamd

Its standard settings say "OK" about a file that is over its limits, and about an encrypted one,
although it has not looked inside. ``docker-compose.yml`` changes that, and ``_try_settings`` makes
sure of it.
"""

import logging
import re
import socket
import struct
import time
import zlib
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

from app.application.scanning import (
    FileLockedError,
    ScanFailedError,
    ScanProblem,
    VirusFoundError,
)
from app.domain.knowledge.documents import MAX_FILE_BYTES
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)

SECONDS_TO_CONNECT = 5
# ClamAV brings new signatures almost every day.
WARN_AFTER = timedelta(days=3)

_PIECE = 64 * 1024
_LONGEST_ANSWER = 4096
_FOUND = re.compile(r"stream: (\S+) FOUND")
_OVER_A_LIMIT = "Heuristics.Limits.Exceeded"
_ENCRYPTED = "Heuristics.Encrypted."
_SIGNATURES = re.compile(r"ClamAV [^/]+/\d+/(.+)")


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    def left(self) -> float:
        left = self._end - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left


class ClamAvScanner:
    def __init__(self, host: str, port: int, *, max_signature_days: int, seconds: float) -> None:
        self._address = (host, port)
        self._max_age = timedelta(days=max_signature_days)
        self._seconds = seconds
        self._settings_are_good = False
        self._outage = Outage(
            logger, "the virus scanner cannot be reached", "the virus scanner answers again"
        )

    def scan(self, path: Path) -> None:
        # No upload is bigger, and ClamAV takes more than this.
        if path.stat().st_size > MAX_FILE_BYTES:
            logger.warning("a file is too big for the virus scan")
            raise ScanFailedError(ScanProblem.SCAN_FAILED)
        # For everything together.
        deadline = _Deadline(self._seconds)
        self._look_at_signatures(deadline)
        if not self._settings_are_good:
            self._try_settings(deadline)
            self._settings_are_good = True
        _judge(self._ask("INSTREAM", deadline, path.read_bytes()))

    def signature_age(self) -> timedelta:
        """For the state of the background work. Raises ``ScanFailedError``."""
        return self._signature_age(_Deadline(2 * SECONDS_TO_CONNECT))

    def _signature_age(self, deadline: _Deadline) -> timedelta:
        answer = self._ask("VERSION", deadline)
        found = _SIGNATURES.fullmatch(answer)
        try:
            if found is None:
                raise ValueError("no signatures")
            made = datetime.strptime(found[1], "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC)
        except ValueError:
            logger.error("the virus scanner names no signatures")
            raise ScanFailedError(ScanProblem.SCANNER_UNAVAILABLE) from None
        return datetime.now(UTC) - made

    def _look_at_signatures(self, deadline: _Deadline) -> None:
        age = self._signature_age(deadline)
        if age > self._max_age:
            logger.error("the virus signatures are too old", extra={"days": age.days})
            raise ScanFailedError(ScanProblem.SCANNER_UNAVAILABLE)
        if age > WARN_AFTER:
            logger.warning("the virus signatures are getting old", extra={"days": age.days})

    def _try_settings(self, deadline: _Deadline) -> None:
        """Two harmless files that it cannot look into. "OK" about one of them is a wrong setting,
        and then its "OK" about any other file means nothing."""
        for content, name in ((_over_the_limits(), _OVER_A_LIMIT), (_encrypted(), _ENCRYPTED)):
            found = _FOUND.fullmatch(self._ask("INSTREAM", deadline, content))
            if found is None or not found[1].startswith(name):
                logger.error("the virus scanner has wrong settings", extra={"missing": name})
                raise ScanFailedError(ScanProblem.SCANNER_UNAVAILABLE)

    def _ask(self, command: str, deadline: _Deadline, content: bytes | None = None) -> str:
        try:
            connection = socket.create_connection(
                self._address, timeout=min(SECONDS_TO_CONNECT, deadline.left())
            )
        except OSError as error:
            self._outage.failed(error)
            raise ScanFailedError(ScanProblem.SCANNER_UNAVAILABLE) from None
        self._outage.worked()
        with connection:
            try:
                _send(connection, deadline, command, content)
                return _receive(connection, deadline)
            except (OSError, ValueError) as error:
                logger.warning("the virus scan broke off", extra={"error": type(error).__name__})
                raise ScanFailedError(ScanProblem.SCAN_FAILED) from None


def _send(
    connection: socket.socket, deadline: _Deadline, command: str, content: bytes | None
) -> None:
    def send(data: bytes) -> None:
        connection.settimeout(deadline.left())
        connection.sendall(data)

    send(f"z{command}\0".encode())
    if content is None:
        return
    for start in range(0, len(content), _PIECE):
        piece = content[start : start + _PIECE]
        send(struct.pack("!I", len(piece)) + piece)
    send(struct.pack("!I", 0))


def _receive(connection: socket.socket, deadline: _Deadline) -> str:
    """Only a whole answer counts: it ends with a zero byte."""
    answer = b""
    while not answer.endswith(b"\0"):
        connection.settimeout(deadline.left())
        piece = connection.recv(_LONGEST_ANSWER)
        if not piece or len(answer) + len(piece) > _LONGEST_ANSWER:
            raise ValueError("no whole answer")
        answer += piece
    return answer[:-1].decode("ascii")


def _judge(answer: str) -> None:
    """Returns only for a clear "nothing found"."""
    if answer == "stream: OK":
        return
    found = _FOUND.fullmatch(answer)
    if found is None:
        logger.warning("the virus scan did not work")
        raise ScanFailedError(ScanProblem.SCAN_FAILED)
    # "FOUND" too, but nobody knows whether these are good. A virus is deleted, and they are not.
    if found[1].startswith(_OVER_A_LIMIT):
        logger.warning("a file is over a limit of the virus scan", extra={"limit": found[1]})
        raise ScanFailedError(ScanProblem.SCAN_FAILED)
    if found[1].startswith(_ENCRYPTED):
        logger.warning("the virus scan cannot look into an encrypted file")
        raise FileLockedError
    logger.warning("a virus was found", extra={"signature": found[1]})
    raise VirusFoundError


def _pdf(*objects: bytes, trailer: bytes = b"") -> bytes:
    body = b"".join(
        b"%d 0 obj\n%b\nendobj\n" % (number, one) for number, one in enumerate(objects, start=1)
    )
    return b"%PDF-1.7\n" + body + b"trailer\n<</Root 1 0 R" + trailer + b">>\nstartxref\n9\n%%EOF\n"


@cache
def _over_the_limits() -> bytes:
    """A small PDF with 101 MB of zeros in it. ClamAV looks into parts of up to 100 MB."""
    packer = zlib.compressobj()
    megabyte = bytes(1024 * 1024)
    zeros = b"".join(packer.compress(megabyte) for _ in range(101)) + packer.flush()
    return _pdf(
        b"<</Type/Catalog>>",
        b"<</Type/EmbeddedFile/Filter/FlateDecode/Length %d>>\nstream\n%b\nendstream"
        % (len(zeros), zeros),
    )


@cache
def _encrypted() -> bytes:
    """It only says that it is encrypted, with a password that nobody knows."""
    secret = b"00" * 32
    return _pdf(
        b"<</Type/Catalog>>",
        b"<</Filter/Standard/V 2/R 3/Length 128/P -4/O<%b>/U<%b>>>" % (secret, secret),
        trailer=b"/Encrypt 2 0 R/ID[<%b><%b>]" % (b"00" * 16, b"00" * 16),
    )
