"""How many people the app can serve at the same time (Doc 11 §14.4, ADR 0016).

    uv run python -m devtools.load --people 200 --processes 1

It makes a database of its own with much made-up data, starts the real API with so many processes,
and lets made-up people use it. Everybody opens a page every 10 seconds, and their app asks twice
every 30 seconds by itself, as the web app does. One of 20 clicks saves something, and some people
send a photo or a message in the chat. The time of a request starts when the person wanted it, and
not when it was sent: so waiting in line counts too.

Afterwards everybody comes back at the same moment, as after a break of the network.

The goal is: 95 of 100 pages within half a second. It ends with 1 when it is missed. Nothing here
contacts Clerk or a model: the keys are made up, and the chat has the stand-in. The numbers are of
this computer, on which the made-up people need a part of the processors too.

Each process has a port of its own, and the requests go to them in turn, as a proxy does it. With
``uvicorn --workers`` they share one port, and one process got ten times as many people as another.

The database stays, so that the next run starts at once. ``--delete`` removes it.
"""

import argparse
import asyncio
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Coroutine, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import cycle
from pathlib import Path
from uuid import uuid4

import httpx2
import redis
import uvicorn
from alembic import command
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

from app.api.auth import build_auth
from app.application.conversations.stand_in import StandInResponder
from app.config import AppEnv, ChatResponder, Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.runs import RunPool
from app.main import create_app
from devtools.much_data import clerk_id, config_of, fill, sign_everybody_in
from tests.clerk import FakeKeyServer, SigningKey, build_verifier, claims, key_server, sign
from tests.images import photo
from tests.integration.signin import FakeClerk

GOAL_MS = 500
CLICK_EVERY_S = 10.0
ASKS_EVERY_S = 30.0
# Longer than a proxy keeps a silent connection. With the 5 seconds of uvicorn, a request
# sometimes comes at the moment when it is closed, and gets no answer.
KEEP_ALIVE_S = 75
_DATABASE = "LOAD_DATABASE_URL"
_KEYS = "LOAD_KEYS_URL"
_FOLDER = "LOAD_FOLDER"
# Nothing else on this computer uses it: tests have 11 to 15.
_REDIS = "redis://localhost:6379/10"


# --- The API --------------------------------------------------------------------------------


def server() -> FastAPI:
    """Each process of the API calls it once. Only the key and the people are made up."""
    settings = Settings(
        app_env=AppEnv.TEST,
        database_url=SecretStr(os.environ[_DATABASE]),
        redis_url=SecretStr(_REDIS),
        storage_folder=Path(os.environ[_FOLDER]),
        chat_responder=ChatResponder.STAND_IN,
        log_level="ERROR",
        _env_file=None,
    )
    app = create_app(settings)
    keys = FakeKeyServer(url=os.environ[_KEYS])
    app.state.auth = build_auth(build_verifier(keys), FakeClerk(), app.state.session_factory)
    # An answer takes about 10 seconds, as with a real model.
    responder = StandInResponder(unit_of_work_factory(app.state.session_factory), pause_s=0.15)
    app.state.runs = RunPool(app.state.session_factory, responder)
    return app


@contextmanager
def _api(url: URL, *, processes: int, port: int, key: SigningKey) -> Iterator[list[str]]:
    with tempfile.TemporaryDirectory() as folder, key_server(key) as keys:
        environment = {
            **os.environ,
            _DATABASE: url.render_as_string(hide_password=False),
            _KEYS: keys.url,
            _FOLDER: folder,
        }
        ports = range(port, port + processes)
        programs = [
            subprocess.Popen(  # noqa: S603 - our own program
                [sys.executable, "-m", "devtools.load", "--serve", str(one)], env=environment
            )
            for one in ports
        ]
        addresses = [f"http://127.0.0.1:{one}" for one in ports]
        try:
            for address, program in zip(addresses, programs, strict=True):
                _wait_for(address, program)
            yield addresses
        finally:
            for program in programs:
                program.terminate()
            for program in programs:
                program.wait(30)


def _wait_for(address: str, program: subprocess.Popen[bytes]) -> None:
    for _ in range(120):
        if program.poll() is not None:
            raise SystemExit("The API has ended. Is the port free?")
        try:
            if httpx2.get(f"{address}/health/ready", timeout=5).status_code == 200:
                return
        except httpx2.TransportError:
            pass
        time.sleep(0.5)
    raise SystemExit("The API did not start.")


# --- The people -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Asked:
    what: str
    # The status, or the name of the error of the connection.
    answer: int | str
    ms: float


@dataclass
class Crowd:
    # Of the processes. The next request goes to the next one.
    addresses: Iterator[str]
    key: SigningKey
    # By technician, jobs that they are working on. By customer, some complaints.
    jobs: dict[int, list[str]]
    complaints: dict[int, list[str]]
    asked: list[Asked] = field(default_factory=list)


_PAGES = {
    "admin": (
        "/reviews/pending",
        "/admin/complaints",
        "/admin/operations/summary",
        "/admin/complaints/overdue",
        "/admin/work-orders",
        "/admin/customers",
        "/admin/technicians/availability",
        "/admin/complaints/statistics",
    ),
    "technician": ("/work-orders/assigned", "/technician/schedule", "/notifications"),
    "customer": ("/complaints", "/me/assets", "/conversations", "/notifications"),
}
_ASKED_BY_THE_APP = {
    "admin": "/reviews/pending",
    "technician": "/work-orders/assigned?status=active",
    "customer": "/conversations",
}


@dataclass
class Person:
    crowd: Crowd
    client: httpx2.AsyncClient
    role: str
    number: int

    def __post_init__(self) -> None:
        self.random = random.Random(self.number)  # noqa: S311 - not for a secret
        now = int(time.time())
        token = sign(self.crowd.key, claims(clerk_id(self.number), exp=now + 3600))
        self.headers = {"Authorization": f"Bearer {token}"}

    async def ask(
        self,
        what: str,
        method: str,
        path: str,
        *,
        wanted: float | None = None,
        body: object = None,
        file: bytes | None = None,
    ) -> httpx2.Response | None:
        """``wanted``: when the person clicked."""
        started = time.perf_counter() if wanted is None else wanted
        headers = self.headers
        if method == "POST":
            headers = {**headers, "Idempotency-Key": uuid4().hex}
        response: httpx2.Response | None = None
        answer: int | str
        try:
            response = await self.client.request(
                method,
                f"{next(self.crowd.addresses)}/api/v1{path}",
                headers=headers,
                json=body,
                files=None if file is None else {"file": ("photo.jpg", file, "image/jpeg")},
            )
            answer = response.status_code
        except httpx2.TransportError as error:
            answer = type(error).__name__
        self.crowd.asked.append(Asked(what, answer, (time.perf_counter() - started) * 1000))
        return response

    async def page(self, wanted: float) -> None:
        await self.ask("a page", "GET", self.random.choice(_PAGES[self.role]), wanted=wanted)

    async def look_again(self, wanted: float) -> None:
        """What the app asks without a click."""
        await asyncio.gather(
            self.ask("a page", "GET", "/notifications/unread", wanted=wanted),
            self.ask("a page", "GET", _ASKED_BY_THE_APP[self.role], wanted=wanted),
        )

    async def save(self, wanted: float) -> None:
        words = f"The machine number {self.random.randrange(10**6)} is loud and then stops."
        jobs = self.crowd.jobs.get(self.number)
        complaints = self.crowd.complaints.get(self.number)
        if self.role == "technician" and jobs:
            body = {"observation_type": "note", "description": words}
            path = f"/work-orders/{self.random.choice(jobs)}/observations"
            await self.ask("saving", "POST", path, wanted=wanted, body=body)
        elif self.role == "customer" and complaints and self.random.random() < 0.5:
            path = f"/complaints/{self.random.choice(complaints)}/notes"
            await self.ask("saving", "POST", path, wanted=wanted, body={"body": words})
        elif self.role == "customer":
            body = {"description": words}
            await self.ask("saving", "POST", "/complaints", wanted=wanted, body=body)
        else:
            await self.page(wanted)

    async def photo(self, wanted: float) -> None:
        complaints = self.crowd.complaints.get(self.number)
        if not complaints:
            await self.page(wanted)
            return
        path = f"/complaints/{self.random.choice(complaints)}/files"
        await self.ask("a photo", "POST", path, wanted=wanted, file=_PHOTO)

    async def chat(self, wanted: float) -> None:
        """One message, and the answer to its end. Counts until the first piece of it."""
        opened = await self.ask("saving", "POST", "/conversations", body={"scope": "complaint"})
        if opened is None or opened.status_code >= 400:
            return
        conversation = opened.json()["conversation_id"]
        path = f"{next(self.crowd.addresses)}/api/v1/conversations/{conversation}/messages"
        headers = {**self.headers, "Idempotency-Key": uuid4().hex}
        answer: int | str
        try:
            async with self.client.stream(
                "POST", path, headers=headers, json={"message": "What about my complaint?"}
            ) as stream:
                answer = stream.status_code
                async for line in stream.aiter_lines():
                    if line.startswith("event: text") or answer != 200:
                        break
                took = (time.perf_counter() - wanted) * 1000
                async for _ in stream.aiter_lines():
                    pass
        except httpx2.StreamConsumed:
            pass
        except httpx2.TransportError as error:
            answer, took = type(error).__name__, (time.perf_counter() - wanted) * 1000
        self.crowd.asked.append(Asked("an answer in the chat", answer, took))

    async def use_the_app(self, end: float) -> None:
        """Everybody has a time of their own, so they do not all come at the same moment."""
        now = time.perf_counter()
        click = now + self.random.random() * CLICK_EVERY_S
        look = now + self.random.random() * ASKS_EVERY_S
        together: set[asyncio.Task[None]] = set()
        while (wanted := min(click, look)) < end:
            await asyncio.sleep(max(0.0, wanted - time.perf_counter()))
            what: Callable[[float], Coroutine[None, None, None]]
            if wanted == look:
                what = self.look_again
                look += ASKS_EVERY_S
            else:
                what = self._next_click()
                click += self.random.expovariate(1 / CLICK_EVERY_S)
            # Nobody waits for the last page before the next click.
            task = asyncio.create_task(what(wanted))
            together.add(task)
            task.add_done_callback(together.discard)
        await asyncio.gather(*together)

    async def only_chat(self, end: float) -> None:
        """One message after the other. After an answer they read it, and think."""
        await asyncio.sleep(self.random.random() * 5)
        while (now := time.perf_counter()) < end:
            await self.chat(now)
            await asyncio.sleep(self.random.uniform(3, 8))

    def _next_click(self) -> Callable[[float], Coroutine[None, None, None]]:
        kind = self.random.random()
        if self.role == "customer" and kind < 0.01:
            return self.photo
        if self.role == "customer" and kind < 0.03:
            return self.chat
        if kind < 0.08:
            return self.save
        return self.page


# As a phone makes it, 12 million pixels.
_PHOTO = b""


def _people(crowd: Crowd, client: httpx2.AsyncClient, many: int) -> list[Person]:
    """Of ten, one is an admin, two are technicians and seven are customers. The customers with the
    most complaints come first."""
    people = []
    for place in range(many):
        if place % 10 == 0:
            role, number = "admin", place // 10 % 100
        elif place % 10 < 3:
            role, number = "technician", 100 + (place // 10 * 2 + place % 10) % 100
        else:
            role, number = "customer", 200 + place
        people.append(Person(crowd, client, role, number))
    return people


# --- What came out --------------------------------------------------------------------------


@dataclass(frozen=True)
class Result:
    name: str
    asked: Sequence[Asked]
    seconds: float

    def reaches_the_goal(self) -> bool:
        pages = [one for one in self.asked if one.what == "a page"]
        return self.failed() == 0 and _part([one.ms for one in pages], 0.95) <= GOAL_MS

    def failed(self) -> int:
        """No answer, or a problem of the server. A complaint that has enough photos already is
        none: the same people come in every run."""
        return sum(1 for one in self.asked if not isinstance(one.answer, int) or one.answer >= 500)

    def show(self) -> None:
        print(f"\n{self.name}: {len(self.asked) / self.seconds:.0f} requests a second")
        by_kind: dict[str, list[Asked]] = defaultdict(list)
        for one in self.asked:
            by_kind[one.what].append(one)
        for what, some in sorted(by_kind.items(), key=lambda one: -len(one[1])):
            times = [one.ms for one in some]
            bad = Counter(str(one.answer) for one in some if one.answer not in (200, 201))
            print(
                f"  {what:<22}{len(some):>6}   middle {_part(times, 0.5):6.0f} ms"
                f"   95% {_part(times, 0.95):6.0f} ms   worst {max(times):6.0f} ms"
                + "".join(f"   {many} x {answer}" for answer, many in bad.items())
            )


def _part(values: Sequence[float], part: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * part))] if ordered else 0.0


async def _use(crowd: Crowd, *, people: int, chats: int, seconds: float) -> list[Result]:
    limits = httpx2.Limits(max_connections=None, max_keepalive_connections=None)
    async with httpx2.AsyncClient(limits=limits, timeout=60) as client:
        everybody = _people(crowd, client, people)
        # The first request of a person looks them up, and each process has to begin.
        for start in range(0, len(everybody), 20):
            await asyncio.gather(
                *(one.ask("", "GET", "/me") for one in everybody[start : start + 20])
            )
        crowd.asked.clear()
        started = time.perf_counter()
        end = started + seconds
        await asyncio.gather(
            *(one.use_the_app(end) for one in everybody),
            *(Person(crowd, client, "customer", 1200 + n).only_chat(end) for n in range(chats)),
        )
        normal = Result(f"{people} people", list(crowd.asked), time.perf_counter() - started)

        crowd.asked.clear()
        started = time.perf_counter()
        await asyncio.gather(*(one.look_again(started) for one in everybody))
        back = Result(
            f"{people} people, all at the same moment",
            list(crowd.asked),
            time.perf_counter() - started,
        )
        return [normal, back]


# --- By hand --------------------------------------------------------------------------------


def _server_of(settings: Settings) -> URL:
    return make_url(settings.database_url.get_secret_value())


def make_database(url: URL, *, complaints: int) -> None:
    admin = create_engine(_server_of(Settings()), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        name = text("SELECT 1 FROM pg_database WHERE datname = :name")
        if connection.scalar(name, {"name": url.database}):
            print(f"The database {url.database} is there already.")
            command.upgrade(config_of(url.render_as_string(hide_password=False)), "head")
            return
        print(f"Making {url.database} with {complaints} complaints. It takes some minutes.")
        # Another name until it is complete.
        half = f"{url.database}_half"
        connection.execute(text(f'DROP DATABASE IF EXISTS "{half}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{half}" TEMPLATE template0'))
        filled = url.set(database=half).render_as_string(hide_password=False)
        command.upgrade(config_of(filled), "head")
        setup_checkpointer(Settings(database_url=SecretStr(filled), _env_file=None))
        fill(filled, complaints=complaints)
        sign_everybody_in(filled)
        connection.execute(text(f'ALTER DATABASE "{half}" RENAME TO "{url.database}"'))
    admin.dispose()


def delete_database(url: URL) -> None:
    admin = create_engine(_server_of(Settings()), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
    admin.dispose()


def _own_records(url: URL) -> tuple[dict[int, list[str]], dict[int, list[str]]]:
    engine = create_engine(url)
    jobs: dict[int, list[str]] = defaultdict(list)
    complaints: dict[int, list[str]] = defaultdict(list)
    number = "substring(u.email from '^u([0-9]+)@')::int"
    with engine.connect() as connection:
        for person, record in connection.execute(
            text(
                f"SELECT {number}, a.work_order_id::text FROM technician_assignments a"  # noqa: S608
                " JOIN technician_profiles t ON t.id = a.technician_profile_id"
                " JOIN users u ON u.id = t.user_id"
                " JOIN work_orders w ON w.id = a.work_order_id"
                " WHERE a.status = 'active' AND w.status = 'in_progress'"
            )
        ):
            jobs[person].append(record)
        for person, record in connection.execute(
            text(
                f"SELECT {number}, c.id::text FROM complaints c"  # noqa: S608
                " JOIN users u ON u.id = c.created_by_user_id"
                " WHERE c.status IN ('pending_admin_review', 'assigned', 'in_progress')"
            )
        ):
            complaints[person].append(record)
    engine.dispose()
    return dict(jobs), dict(complaints)


def _main() -> int:
    parser = argparse.ArgumentParser(prog="python -m devtools.load")
    parser.add_argument("--people", type=int, nargs="+", default=[200, 600])
    parser.add_argument("--chats", type=int, default=0, help="more people, who only chat")
    parser.add_argument("--processes", type=int, default=1, help="of the API")
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--complaints", type=int, default=200_000)
    parser.add_argument("--port", type=int, default=8030)
    parser.add_argument("--json", type=Path, help="write the numbers into this file too")
    parser.add_argument("--delete", action="store_true", help="only delete the database")
    parser.add_argument("--serve", type=int, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.serve:
        uvicorn.run(
            server(),
            host="127.0.0.1",
            port=options.serve,
            log_level="error",
            timeout_keep_alive=KEEP_ALIVE_S,
        )
        return 0
    url = _server_of(Settings()).set(database=f"fieldops_load_{options.complaints}")
    if options.delete:
        delete_database(url)
        return 0
    make_database(url, complaints=options.complaints)
    global _PHOTO
    _PHOTO = photo(size=(4000, 3000))
    key = SigningKey.new()
    results: list[Result] = []
    with redis.Redis.from_url(_REDIS) as client:
        client.flushdb()  # Whoever has reported ten problems in the last run may do it again.
    with _api(url, processes=options.processes, port=options.port, key=key) as addresses:
        jobs, complaints = _own_records(url)
        for people in options.people:
            crowd = Crowd(cycle(addresses), key, jobs, complaints)
            for result in asyncio.run(
                _use(crowd, people=people, chats=options.chats, seconds=options.seconds)
            ):
                result.show()
                results.append(result)
    if options.json is not None:
        options.json.write_text(
            json.dumps(
                {
                    one.name: [(asked.what, asked.answer, round(asked.ms)) for asked in one.asked]
                    for one in results
                }
            ),
            encoding="utf-8",
        )
    if results[0].reaches_the_goal():
        print(f"\nThe goal is reached with {options.people[0]} people.")
        return 0
    print(f"\nThe goal is missed with {options.people[0]} people: 95% within {GOAL_MS} ms.")
    return 1


if __name__ == "__main__":
    sys.exit(_main())
