"""PostgreSQL, Redis, the disk, or the services of others are away (Doc 11 §14.4, ADR 0016)."""

import threading
import time
from pathlib import Path

import httpx2
import pytest

from tests.images import pdf
from tests.integration.failures.house import House, build_house
from tests.integration.failures.way import ADMIN, CUSTOMERS, PHOTO, Way

pytestmark = pytest.mark.failures


def _waiting(house: House) -> int:
    return house.number("SELECT count(*) FROM outbox_events WHERE status = 'pending'")


# --- PostgreSQL -----------------------------------------------------------------------------


def test_postgresql_dies_while_people_save(house: House) -> None:
    """Whoever heard "saved" finds it. Whoever heard nothing sends it again, and it is there
    once."""
    house.api()
    saved: list[tuple[str, str]] = []
    stop = threading.Event()

    def people(number: int) -> None:
        person, count = house.person(CUSTOMERS[number % 2]), 0
        while not stop.is_set():
            words = f"Machine {number}-{count} is loud."
            body = {"description": words, "confirm_not_duplicate": True}
            saved.append((person.send("/complaints", body)["complaint_id"], words))
            count += 1

    threads = [threading.Thread(target=people, args=(n,), daemon=True) for n in range(8)]
    for thread in threads:
        thread.start()
    for _ in range(3):
        time.sleep(1.5)
        house.postgres.kill()
        time.sleep(0.5)
        house.postgres.start_again()
    time.sleep(1)
    stop.set()
    for thread in threads:
        thread.join(60)
        assert not thread.is_alive()

    house.nobody_has_ended()
    there = house.sql("SELECT id::text, description FROM complaints")
    assert sorted(tuple(one) for one in there) == sorted(saved)
    assert len(saved) > 30
    # Each with its entry in the audit and its event, or none of the three.
    for entries in (
        "SELECT count(*) FROM audit_events WHERE action = 'complaint.created'",
        "SELECT count(*) FROM outbox_events WHERE event_type = 'ComplaintCreated'",
    ):
        assert house.number(entries) == len(saved)


def test_postgresql_stands_still(tmp_path: Path) -> None:
    """It does not refuse, it says nothing. Everybody gets an answer, and all programs go on."""
    with build_house(tmp_path, DB_STATEMENT_TIMEOUT_MS="2000", DB_CONNECT_TIMEOUT_S="2") as house:
        house.everything()
        customer = house.person(CUSTOMERS[0])
        first = Way(house, 0)
        first.report()

        house.postgres.freeze()
        try:
            started = time.monotonic()
            answers = [customer.once("/complaints").status_code for _ in range(2)]
            assert set(answers) == {503}
            # Two seconds for the statement, five more for the way, and a new connection.
            assert time.monotonic() - started < 25
            assert customer.once("/me").status_code == 503
        finally:
            house.postgres.go_on()

        assert customer.until_answered("/complaints", seconds=10).status_code == 200
        first.assign()
        first.work()
        first.confirm()
        house.nobody_has_ended()
        assert house.mistakes == []


# --- Redis ----------------------------------------------------------------------------------


def test_redis_forgets_everything(house: House) -> None:
    """The dispatcher has sent the events, and Redis has lost them before a worker saw one."""
    house.api()
    house.dispatcher()
    ways = [Way(house, number) for number in range(5)]
    for way in ways:
        way.report()
    house.wait(lambda: not _waiting(house), "all events are sent")
    house.redis_forgets()
    house.worker()

    # Without the regular job, nothing would happen any more.
    time.sleep(3)
    assert house.number("SELECT count(*) FROM workflow_runs") == 0
    runs = "SELECT count(*) FROM workflow_runs WHERE execution_status = 'waiting_for_human'"
    house.until_done(lambda: house.number(runs) == len(ways), "all complaints wait for an admin")
    assert house.number("SELECT count(*) FROM workflow_runs") == len(ways)
    ways[0].assign()


# --- The disk -------------------------------------------------------------------------------


def test_the_disk_of_the_database_is_full(tmp_path: Path) -> None:
    with build_house(tmp_path, disk_mb=400) as house:
        house.api()
        way = Way(house, 0)
        way.report()
        before = house.number("SELECT count(*) FROM complaints")

        house.postgres.fill_the_disk()
        customer = house.person(CUSTOMERS[0])
        body = {"description": "It leaks. " * 380, "confirm_not_duplicate": True}
        answers: list[httpx2.Response] = []
        for _ in range(400):
            answers.append(customer.once("/complaints", body, key=f"full-{len(answers):04}"))
            if answers[-1].status_code != 201:
                break
        # First it writes into the space that it has. Then it says no, and the app says so too.
        assert answers[-1].status_code == 503, answers[-1].text
        assert customer.until_answered("/complaints", seconds=30).status_code == 200

        house.postgres.make_space()
        body = {"description": "It leaks again.", "confirm_not_duplicate": True}
        customer.send("/complaints", body)
        good = sum(answer.status_code == 201 for answer in answers)
        assert house.number("SELECT count(*) FROM complaints") == before + good + 1
        house.dispatcher()
        house.worker()
        way.assign()
        assert house.mistakes == []


# --- The others -----------------------------------------------------------------------------


def test_the_services_of_others_are_away(tmp_path: Path) -> None:
    """The keys of Clerk, the virus scanner and the provider of the emails, all at once. A
    complaint goes its whole way with the forms."""
    with build_house(tmp_path, MALWARE_SCANNER="clamav", CLAMAV_PORT="1") as house:
        house.everything()
        for email in (ADMIN, *CUSTOMERS):
            house.person(email).get("/me")
        house.keys.broken = True
        house.post.close()

        way = Way(house, 0)
        way.whole()
        invoice = ("invoice.pdf", pdf(), "application/pdf")
        refused = Way(house, 2)
        refused.report()
        sent = refused.customer.send(f"{refused.path}/files", file=invoice)["id"]
        content = f"/files/{sent}/content"
        refused.refuse()

        # Nobody opens a file that nobody has checked, and an email that did not go out waits.
        time.sleep(3)
        assert refused.customer.until_answered(content).status_code == 409
        assert house.post.delivered == {}
        house.nobody_has_ended()

        house.post.open()
        house.kill("worker")
        house.more["MALWARE_SCANNER"] = "fake"
        house.worker()
        house.until_done(
            lambda: refused.customer.until_answered(content).status_code == 200, "it is scanned"
        )
        assert house.mistakes == []


def test_nobody_works_for_a_day(house: House) -> None:
    """No dispatcher and no worker for 23 hours, and people go on. Afterwards everything is done
    once."""
    house.api()
    ways = [Way(house, number) for number in range(12)]
    for way in ways:
        way.report()
        if way.number % 3 == 2:
            way.refuse()
    house.time_passes(hours=23)
    assert _waiting(house) >= len(ways)

    house.dispatcher()
    house.worker()

    refused = [way for way in ways if way.number % 3 == 2]
    others = [way for way in ways if way.number % 3 != 2]
    house.wait(lambda: len(house.post.delivered) >= len(refused), "the emails go out", 60)
    for way in others:
        way.assign()
    # The others wait for an admin or a technician. Whoever was refused before a worker came needs
    # no workflow any more.
    house.wait(lambda: house.open_work() == {"workflows": len(others)}, "everything is handled")
    subjects = [one["subject"] for one in house.post.delivered.values()]
    assert len(set(subjects)) == len(subjects)


def test_a_photo_does_not_fit_on_the_disk(house: House) -> None:
    """The folder of the files cannot be used, and the rest of the app can."""
    house.api()
    way = Way(house, 0)
    way.report()
    folder = house.settings.storage_folder / "evidence"
    folder.rename(folder.with_name("moved"))
    # A file where the folder should be: nothing can be saved under it.
    folder.write_text("no folder", encoding="utf-8")
    files = house.number("SELECT count(*) FROM evidence_items")

    answer = way.customer.once(f"{way.path}/files", key="too-big-for-the-disk", file=PHOTO)

    assert answer.status_code == 503, answer.text
    assert way.customer.get(way.path)["description"] == way.words
    folder.unlink()
    folder.with_name("moved").rename(folder)
    again = way.customer.once(f"{way.path}/files", key="too-big-for-the-disk", file=PHOTO)
    assert again.status_code == 201, again.text
    assert house.number("SELECT count(*) FROM evidence_items") == files + 1
