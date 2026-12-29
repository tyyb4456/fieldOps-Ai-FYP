"""A bad day (Doc 11 §14.4, ADR 0016). People work all the time, and meanwhile one program after the
other is killed, PostgreSQL too, and Redis forgets everything.

People only see that something takes longer. At the end each complaint is there once, with one job
and one report, nobody got a message or an email twice, and nothing is left behind.

``BAD_DAY_SECONDS`` makes it longer, and ``BAD_DAY_SEED`` repeats one.
"""

import os
import random
import threading
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from app.infrastructure.storage.inventory import compare, expected_files
from tests.integration.failures.house import House, build_house
from tests.integration.failures.way import Way

pytestmark = pytest.mark.failures

SECONDS = float(os.environ.get("BAD_DAY_SECONDS", "90"))
SEED = int(os.environ.get("BAD_DAY_SEED", random.randrange(10**6)))  # noqa: S311
PEOPLE = 6


class Chaos:
    """Whatever dies is started again, as a server does it."""

    def __init__(self, house: House, seed: int) -> None:
        self.house = house
        self.random = random.Random(seed)  # noqa: S311 - not for a secret
        self.done: Counter[str] = Counter()

    def _wait(self, least: float, most: float) -> None:
        time.sleep(self.random.uniform(least, most))

    def the_api(self) -> None:
        self.house.kill("api")
        self._wait(0, 2)
        self.house.api()

    def a_worker(self) -> None:
        self.house.kill("worker")
        self._wait(0, 2)
        self.house.worker()

    def the_dispatcher(self) -> None:
        self.house.kill("dispatcher")
        self._wait(0, 2)
        self.house.dispatcher()

    def postgresql(self) -> None:
        self.house.postgres.kill()
        self._wait(0, 3)
        self.house.postgres.start_again()

    def redis_forgets(self) -> None:
        self.house.redis_forgets()

    def redis_is_away(self) -> None:
        self.house.redis_proxy.cut()
        self._wait(1, 4)
        self.house.redis_proxy.restore()

    def time_passes(self) -> None:
        """What was lost is only looked for after some time."""
        self.house.time_passes(minutes=40)

    def go_on(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        actions: list[Callable[[], None]] = [
            self.the_api,
            self.a_worker,
            self.the_dispatcher,
            self.postgresql,
            self.redis_forgets,
            self.redis_is_away,
        ]
        while time.monotonic() < end:
            # Each of them once, before one comes again.
            self.random.shuffle(actions)
            for action in actions:
                if time.monotonic() > end:
                    return
                print(f">> {action.__name__}", flush=True)
                action()
                self.done[action.__name__] += 1
                self._wait(0.5, 3)
                if self.random.random() < 0.4:
                    self.time_passes()


def test_a_bad_day(tmp_path: Path) -> None:
    print(f">> BAD_DAY_SEED={SEED}")
    ways: list[Way] = []
    problems: list[BaseException] = []
    lock, day_is_over = threading.Lock(), threading.Event()

    with build_house(tmp_path) as house:
        house.everything()

        def people() -> None:
            while not day_is_over.is_set():
                with lock:
                    way = Way(house, len(ways), seconds=SECONDS + 240)
                    ways.append(way)
                try:
                    if way.number % 3 == 2:
                        way.report()
                        way.refuse()
                    else:
                        way.whole()
                except BaseException as error:
                    problems.append(error)
                    return

        threads = [threading.Thread(target=people, daemon=True) for _ in range(PEOPLE)]
        for thread in threads:
            thread.start()
        chaos = Chaos(house, SEED)
        with house.beat():
            chaos.go_on(SECONDS)
            day_is_over.set()
            print(">> the day is over", flush=True)
            end = time.monotonic() + 200
            while any(thread.is_alive() for thread in threads) or house.open_work():
                assert not problems, problems
                house.nobody_has_ended()
                assert time.monotonic() < end, house.open_work()
                house.time_passes(minutes=40)
                time.sleep(6)
        assert not problems, problems
        again = sum(person.again for way in ways for person in (way.admin, way.customer))
        print(f">> {len(ways)} complaints, {again} requests sent again, {dict(chaos.done)}")
        _all_is_well(house, ways)


def _all_is_well(house: House, ways: list[Way]) -> None:
    refused = [way for way in ways if way.number % 3 == 2]
    finished = [way for way in ways if way.number % 3 != 2]
    assert len(finished) >= 5, "too little work to say anything"
    assert house.mistakes == []
    assert house.postgres.deadlocks_of_the_app() == []

    # Each complaint is there once, however often it was sent.
    saved = house.sql("SELECT id::text, description, status FROM complaints")
    assert sorted((id_, words) for id_, words, _ in saved) == sorted(
        (way.complaint_id, way.words) for way in ways
    )
    status = {id_: one for id_, _, one in saved}
    assert {status[way.complaint_id] for way in finished} == {"completed"}
    assert {status[way.complaint_id] for way in refused} <= {"rejected"}

    # One job, one report and one text for the customer.
    for table in ("work_orders", "completion_submissions", "completion_reports"):
        by_complaint = (
            f"SELECT count(*) FROM {table} t JOIN work_orders w ON w.id = t.work_order_id"  # noqa: S608
            if table != "work_orders"
            else "SELECT count(*) FROM work_orders w"
        )
        numbers = house.sql(f"{by_complaint} GROUP BY w.complaint_id")
        assert [number for (number,) in numbers] == [1] * len(finished), table
    assert house.number("SELECT count(*) FROM technician_assignments") == len(finished)

    # Nothing has failed for good.
    assert house.sql("SELECT task_name, error_class FROM task_failures WHERE status = 'open'") == []
    failed = "SELECT last_error_code FROM workflow_runs WHERE execution_status = 'failed'"
    assert house.sql(failed) == []
    # Nobody did something twice, and nobody was told twice.
    twice = "SELECT {what}, count(*) FROM {table} GROUP BY {what} HAVING count(*) > 1"
    for table, what in (
        ("notifications", "recipient_user_id, type, complaint_id, source_id"),
        ("approval_decisions", "approval_request_id"),
        ("complaint_status_history", "complaint_id, new_status"),
    ):
        assert house.sql(twice.format(table=table, what=what)) == [], table
    once = ("complaint.created", "complaint.approved", "complaint.rejected", "complaint.completed")
    actions = house.sql(
        "SELECT action, resource_id::text FROM audit_events WHERE action = ANY(:once)",
        once=list(once),
    )
    assert max(Counter(tuple(one) for one in actions).values()) == 1

    # One email about each refusal.
    told = Counter(
        (one["to"][0] if isinstance(one["to"], list) else one["to"], one["subject"])
        for one in house.post.delivered.values()
    )
    assert max(told.values()) == 1
    assert sum("not accepted" in subject.lower() for _, subject in told) == len(refused)

    # Each photo has its row, and each row has its photo.
    with house.engine.connect() as connection:
        files = compare(expected_files(connection), house.settings.storage_folder, read_all=True)
    assert (files.missing, files.damaged, files.without_row) == ((), (), ())
    assert files.expected >= len(ways)
