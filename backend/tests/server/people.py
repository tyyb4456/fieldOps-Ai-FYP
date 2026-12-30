"""People who work while something is done with the server, and what they notice of it."""

import threading
import time
from collections import Counter
from dataclasses import dataclass, field

import httpx2

from tests.integration.failures.way import ADMIN, Way
from tests.server.package import Package


@dataclass
class Away:
    """How long somebody who asks all the time got no good answer."""

    longest: float = 0.0
    refused: Counter[str] = field(default_factory=Counter)
    asked: int = 0


class People:
    """``with People(server, 4) as people``: at the end, everybody finishes what they have begun."""

    def __init__(self, server: Package, count: int, *, first: int = 100) -> None:
        self.server, self.first = server, first
        self.ways: list[Way] = []
        self.problems: list[BaseException] = []
        self.api, self.page = Away(), Away()
        self._lock, self._is_over = threading.Lock(), threading.Event()
        headers = server.person(ADMIN).headers
        self._threads = [
            *(threading.Thread(target=self._work, daemon=True) for _ in range(count)),
            threading.Thread(target=self._ask, args=("/api/v1/me", headers, self.api), daemon=True),
            threading.Thread(target=self._ask, args=("/", {}, self.page), daemon=True),
        ]

    def __enter__(self) -> "People":
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, kind: object, *_: object) -> None:
        self._is_over.set()
        for thread in self._threads:
            thread.join(300 if kind is None else 5)
        if kind is None:
            assert self.problems == []
            assert not any(thread.is_alive() for thread in self._threads)

    def _work(self) -> None:
        while not self._is_over.is_set():
            with self._lock:
                way = Way(self.server, self.first + len(self.ways), seconds=600)  # type: ignore[arg-type]
                self.ways.append(way)
            try:
                if way.number % 3 == 2:
                    way.report()
                    way.refuse()
                else:
                    way.whole()
            except BaseException as error:
                self.problems.append(error)
                return

    def _ask(self, path: str, headers: dict[str, str], away: Away) -> None:
        """Without trying again: what a person sees who presses a button just now."""
        good = time.monotonic()
        while not self._is_over.is_set():
            away.asked += 1
            try:
                answer = httpx2.get(f"{self.server.address}{path}", headers=headers, timeout=60)
                problem = "" if answer.status_code == 200 else str(answer.status_code)
            except httpx2.TransportError as error:
                problem = type(error).__name__
            now = time.monotonic()
            # Also a good answer can have taken long.
            away.longest = max(away.longest, now - good)
            if problem:
                away.refused[problem] += 1
            else:
                good = now
            time.sleep(0.1)

    def said(self) -> str:
        again = sum(
            person.again
            for way in self.ways
            for person in (way.admin, way.customer, getattr(way, "technician", None))
            if person is not None
        )
        api = self.api
        return (
            f">> {len(self.ways)} complaints, {again} requests sent again;"
            f" the API was away for {api.longest:.1f} s at most"
            f" ({sum(api.refused.values())} of {api.asked} refused: {dict(api.refused)}),"
            f" the page for {self.page.longest:.1f} s ({dict(self.page.refused)})"
        )


def nothing_is_lost_and_nothing_twice(server: Package, ways: list[Way]) -> None:
    """The same as at the end of a bad day (``test_bad_day``)."""
    refused = [way for way in ways if way.number % 3 == 2]
    finished = [way for way in ways if way.number % 3 != 2]
    assert finished, "too little work to say anything"
    assert server.mistakes == []

    def all_are_done() -> bool:
        rows = dict(server.sql("SELECT id::text, status FROM complaints"))
        return {rows[way.complaint_id] for way in finished} == {"completed"} and {
            rows[way.complaint_id] for way in refused
        } <= {"rejected"}

    server.wait(all_are_done, "every complaint has ended", 60)
    saved = Counter(words for (words,) in server.sql("SELECT description FROM complaints"))
    assert {saved[way.words] for way in ways} == {1}
    ids = ", ".join(f"'{way.complaint_id}'" for way in finished)
    for table in ("completion_submissions", "completion_reports", "technician_assignments"):
        numbers = server.sql(
            f"SELECT count(*) FROM {table} t JOIN work_orders w ON w.id = t.work_order_id"  # noqa: S608
            f" WHERE w.complaint_id IN ({ids}) GROUP BY w.complaint_id"
        )
        assert numbers == [("1",)] * len(finished), table
    # A task that failed for good, a complaint that stopped, and whatever was done twice.
    for problem in (
        "SELECT task_name, error_class FROM task_failures WHERE status = 'open'",
        "SELECT last_error_code FROM workflow_runs WHERE execution_status = 'failed'",
        "SELECT event_type, last_error FROM outbox_events WHERE status = 'failed'",
        *(
            f"SELECT {what}, count(*) FROM {table} GROUP BY {what} HAVING count(*) > 1"  # noqa: S608
            for table, what in (
                ("notifications", "recipient_user_id, type, complaint_id, source_id"),
                ("approval_decisions", "approval_request_id"),
                ("complaint_status_history", "complaint_id, new_status"),
            )
        ),
    ):
        assert server.sql(problem) == [], problem
    told = Counter((str(one["to"]), one["subject"]) for one in server.told("email"))
    assert not told or max(told.values()) == 1
