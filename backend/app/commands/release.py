"""``python -m app.commands.release``: what ``fieldops release`` and ``fieldops back`` ask the app
(ADR 0016, Phase 12, Part I). A person uses only the script.

    judge     may the older app run with the newer database? It reads two lines of ``facts.py``:
              first the older app, then the version that has changed the database
    drain     waits until the workers have done what is in the queues now
    alive     waits until every program was seen after a moment that has just been
    ask       asks the proxy for the app, as somebody from outside does

It is a program of its own, and not one of ``app.commands``, because ``judge`` needs no settings.
"""

import argparse
import json
import ssl
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from http.client import HTTPException, HTTPResponse, HTTPSConnection
from socket import create_connection
from typing import Any
from urllib.parse import urlsplit

import redis

from app.application.background_state import Facts
from app.commands.facts import NOT_KNOWN
from app.config import Settings
from app.infrastructure.background_state import look
from app.workers.jobs import Queue
from app.workers.watched import expected_work

YES, NO, NEVER = 0, 3, 4
# Where Celery keeps the messages that a worker has taken.
TAKEN = "unacked"

_WORDS = {
    "workflow": "the workflow of a complaint has another version",
    "checkpoints": "the library of the workflow has another version",
    "messages": "the messages to the workers have another version",
}


@dataclass(frozen=True, slots=True)
class Judgement:
    # Changes of the database that the older app does not know.
    comes: tuple[str, ...]
    # Why the older app does not work with it. None of them: it does.
    reasons: tuple[str, ...]
    # The newer one is no newer version of the same app.
    is_impossible: bool = False

    @property
    def code(self) -> int:
        return NEVER if self.is_impossible else NO if self.reasons else YES


def judge(
    older: Mapping[str, Any],
    newer: Mapping[str, Any],
    *,
    at: str | None = None,
    knows: str | None = None,
    only_database: bool = False,
) -> Judgement:
    """``at``: the version that the database has, when it is not the newest of ``newer``.
    ``knows``: the version that it has now, and that ``newer`` must know to change it further.
    ``only_database``: no program of the newer version has ever run."""
    before, after = older.get("migrations"), newer.get("migrations")
    if not isinstance(before, list) or not isinstance(after, list) or not before or not after:
        return Judgement((), ("nobody can say which database it needs",), is_impossible=True)
    order = [one["revision"] for one in after]
    head = before[-1]["revision"]
    end = at or order[-1]
    for one in (head, end, knows or end):
        if one not in order:
            why = f"the newer version does not know {one} of the database"
            return Judgement((), (why,), is_impossible=True)
    new = after[order.index(head) + 1 : order.index(end) + 1]
    reasons = []
    for one in new:
        oldest = one["oldest_app"]
        # It works with every app from this one on.
        if oldest not in order or order.index(oldest) > order.index(head):
            reasons.append(f"{one['revision']} changes the database so that it needs a newer app")
    for name, words in () if only_database else _WORDS.items():
        old, now = older.get(name, NOT_KNOWN), newer.get(name, NOT_KNOWN)
        if old != now or old == NOT_KNOWN:
            reasons.append(words)
    return Judgement(tuple(one["revision"] for one in new), tuple(reasons))


def drain(
    client: redis.Redis,
    *,
    seconds: float,
    clock: Callable[[], float] = time.monotonic,
    wait: Callable[[float], None] = time.sleep,
) -> bool:
    """Whether everything that is in the queues now was done. New messages do not matter: when a
    queue was empty once, whatever was in it before is with a worker. And when the messages that
    are with a worker then are no longer there, they are done."""
    end = clock() + seconds
    full = {queue.value for queue in Queue}
    taken: set[Any] | None = None
    while clock() < end:
        if full:
            full -= {name for name in full if not client.llen(name)}
            # Between the queue and the list of what is taken, a message is in neither for a moment.
        else:
            now = set(client.hkeys(TAKEN))
            taken = now if taken is None else taken & now
            if not taken:
                return True
        wait(0.5)
    return False


def silent(facts: Facts, since: timedelta) -> list[str]:
    """Who was not seen since then. A worker that ends again and again looks fine to Docker for a
    moment, and the alerts wait some minutes, because everybody may be away for a short time."""
    seen = {"API": facts.api, "dispatcher": facts.dispatcher, "beat": facts.beat}
    seen |= {f"worker for {queue}": age for queue, age in facts.queues.items()}
    return [name for name, age in seen.items() if age is None or age > since]


def ask(address: str, name: str, path: str = "/health/live") -> int | None:
    """The status, or None. The certificate is not checked: the state looks after it, and a server
    that waits for its first one must be able to go on."""
    host, _, port = address.partition(":")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = HTTPSConnection(name, timeout=10)
    try:
        plain = create_connection((host, int(port or 443)), timeout=10)
        connection.sock = context.wrap_socket(plain, server_hostname=name)
        connection.request("GET", path)
        answer: HTTPResponse = connection.getresponse()
        return answer.status
    except (OSError, HTTPException):
        return None
    finally:
        connection.close()


# --- As a program -------------------------------------------------------------------------------


def _judge(options: argparse.Namespace) -> int:
    older, newer = (json.loads(line) for line in sys.stdin.read().splitlines()[:2])
    found = judge(
        older, newer, at=options.at, knows=options.knows, only_database=options.only_database
    )
    if found.is_impossible:
        print(f"This is not possible: {found.reasons[0]}.")
    elif found.comes:
        print(f"Changes of the database: {', '.join(found.comes)}.")
    else:
        print("The database stays as it is.")
    if not found.is_impossible:
        for reason in found.reasons:
            print(f"  - {reason}")
    return found.code


def _drain(seconds: float) -> int:
    url = Settings().redis_url.get_secret_value()
    try:
        with redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=10) as client:
            done = drain(client, seconds=seconds)
    except (redis.RedisError, OSError):
        done = False
    if not done:
        print(
            f"The workers have not done everything after {seconds:.0f} seconds. What is left waits,"
            " and is sent again."
        )
    return 0 if done else 1


def _alive(seconds: float) -> int:
    settings, started = Settings(), time.monotonic()
    while True:
        passed = time.monotonic() - started
        missing = silent(look(settings, expected_work()), timedelta(seconds=passed))
        if not missing:
            return 0
        if passed > seconds:
            print(f"Not seen for {passed:.0f} seconds: {', '.join(missing)}.")
            return 1
        time.sleep(5)


def _ask() -> int:
    settings = Settings()
    name = urlsplit(settings.frontend_url).hostname or ""
    if settings.proxy_address is None:
        print("PROXY_ADDRESS is missing.", file=sys.stderr)
        return 2
    end = time.monotonic() + 30
    while (status := ask(settings.proxy_address, name)) != 200:
        if time.monotonic() > end:
            print(f"The proxy does not lead to the app: {status or 'no answer'}.")
            return 1
        time.sleep(1)
    return 0


def main(arguments: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.commands.release")
    commands = parser.add_subparsers(dest="command", required=True)
    judging = commands.add_parser("judge")
    judging.add_argument("--at", help="the version that the database has")
    judging.add_argument("--knows", help="the version that it has now")
    judging.add_argument("--only-database", action="store_true")
    commands.add_parser("drain").add_argument("--seconds", type=float, default=120)
    commands.add_parser("alive").add_argument("--seconds", type=float, default=180)
    commands.add_parser("ask")
    options = parser.parse_args(arguments)
    if options.command == "judge":
        return _judge(options)
    if options.command == "drain":
        return _drain(options.seconds)
    if options.command == "alive":
        return _alive(options.seconds)
    return _ask()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
