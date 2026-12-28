"""One program dies right after it saved something, and before anybody heard of it (ADR 0016)."""

import json
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from app.workers.celery_app import build_celery
from app.workers.jobs import REGULAR_JOBS, Queue, delete_old_data
from tests.images import pdf as small_pdf
from tests.integration.failures.house import House
from tests.integration.failures.programs import EXIT_CODE
from tests.integration.failures.way import ADMIN, CUSTOMERS, PHOTO, Way
from tests.pdfs import pdf

pytestmark = pytest.mark.failures


# --- The API ------------------------------------------------------------------------------


def _complaint(house: House) -> str:
    way = Way(house, 0)
    way.report()
    return way.complaint_id


@pytest.mark.parametrize("what", ["complaint", "photo"])
def test_the_api_dies_after_saving_and_the_app_sends_it_again(house: House, what: str) -> None:
    """The person only knows that there was no answer. The second try finds the first one."""
    customer = house.person(CUSTOMERS[0])
    house.api()
    if what == "complaint":
        path, table = "/complaints", "complaints"
        sent: Any = {"body": {"description": "It leaks.", "confirm_not_duplicate": True}}
    else:
        path, table = f"/complaints/{_complaint(house)}/files", "evidence_items"
        sent = {"file": PHOTO}
    count = f"SELECT count(*) FROM {table}"  # noqa: S608
    before = house.number(count)
    house.kill("api")
    house.api(HOUSE_FAULT=f"exit_after:{table}")

    key = uuid4().hex
    with pytest.raises(httpx2.TransportError):
        customer.once(path, key=key, **sent)
    house.wait(lambda: house.has_ended("api") == EXIT_CODE, "the API has died")
    house.api()
    answer = customer.until_answered(path, key=key, **sent)

    assert answer.status_code == 201, answer.text
    assert house.number(count) == before + 1
    if what == "photo":
        (row,) = house.sql("SELECT id::text, storage_key FROM evidence_items ORDER BY created_at")[
            -1:
        ]
        assert row[0] == answer.json()["id"]
        shown = customer.until_answered(f"/files/{row[0]}/content")
        assert shown.status_code == 200
    # No half files.
    assert not list(house.settings.storage_folder.rglob("*.part"))


def test_the_api_dies_during_an_answer(house: House) -> None:
    customer = house.person(CUSTOMERS[0])
    house.api(HOUSE_FAULT="exit_after:agent_run_events")
    chat = customer.send("/conversations", {"scope": "complaint"})["conversation_id"]
    path, key = f"/conversations/{chat}/messages", uuid4().hex
    with pytest.raises(httpx2.TransportError):
        customer.once(path, {"message": "What about my pump?"}, key=key)
    house.wait(lambda: house.has_ended("api") == EXIT_CODE, "the API has died")

    # The app comes back, and nobody works on the answer any more. After half a minute it says so.
    house.api()
    house.time_passes(minutes=1)

    def run() -> str:
        (one,) = house.sql("SELECT status FROM agent_runs")
        return str(one[0])

    house.wait(lambda: run() == "interrupted", "the answer is interrupted", 40)
    (question,) = [one for one in customer.get(path)["items"] if one["type"] == "user"]
    assert question["content"] == "What about my pump?"
    (run_id,) = [str(one) for (one,) in house.sql("SELECT id FROM agent_runs")]

    again = customer.once(f"/conversations/{chat}/runs/{run_id}/retry", key=uuid4().hex)

    assert again.status_code == 200, again.text
    assert "event: message_completed" in again.text
    messages = [one["type"] for one in customer.get(path)["items"]]
    assert messages.count("user") == 1


# --- The workers ----------------------------------------------------------------------------

SKILLS = "code,name\n" + "\n".join(f"SKILL_{n},Skill {n}" for n in range(130)) + "\n"


@pytest.mark.parametrize("table", ["import_jobs", "import_rows", "skill_catalog"])
def test_a_worker_dies_during_an_import(house: House, table: str) -> None:
    """When it has claimed it, when it has checked the rows, and in the middle of applying them."""
    admin = house.person(ADMIN)
    house.api()
    house.dispatcher()
    house.worker(PROOF_FAULT=f"exit_after:{table}")
    before = house.number("SELECT count(*) FROM skill_catalog")
    file = ("skills.csv", SKILLS.encode(), "text/csv")
    sent = admin.send("/admin/imports", file=file, form={"type": "skills"})
    path = f"/admin/imports/{sent['import_id']}"

    house.until_done(lambda: admin.get(path)["status"] == "validated", "the import is checked")
    admin.send(f"{path}/commit", {"expected_version": admin.get(path)["version"]})
    house.until_done(lambda: admin.get(path)["status"] == "completed", "the import is applied")

    assert house.fault_has_fired()
    counts = "SELECT total_count, applied_count, error_count FROM import_jobs"
    assert house.sql(counts) == [(130, 130, 0)]
    assert house.number("SELECT count(*) FROM skill_catalog") == before + 130
    codes = "SELECT count(DISTINCT code) FROM skill_catalog"
    assert house.number(codes) == before + 130


@pytest.mark.parametrize("table", ["ingestion_jobs", "knowledge_doc_versions"])
def test_a_worker_dies_during_the_check_of_a_document(house: House, table: str) -> None:
    admin = house.person(ADMIN)
    house.api()
    house.dispatcher()
    house.worker(PROOF_FAULT=f"exit_after:{table}")
    details = {
        "title": "Pump",
        "doc_type": "manual",
        "publisher": "Acme",
        "revision": "A",
        "equipment": [{"manufacturer": "Acme", "model": "P-1"}],
    }
    file = ("manual.pdf", pdf(3), "application/pdf")
    document = admin.send("/knowledge/documents", file=file, form={"details": json.dumps(details)})[
        "document_id"
    ]

    def checked() -> bool:
        (version,) = admin.get(f"/knowledge/documents/{document}")["versions"]
        return bool(version["status"] == "checked")

    house.until_done(checked, "the document is checked")
    assert house.fault_has_fired()
    assert house.sql("SELECT page_count FROM knowledge_doc_versions") == [(3,)]


def test_a_worker_dies_during_the_scan_of_a_file(house: House) -> None:
    house.everything()
    complaint = _complaint(house)
    house.kill("worker")
    house.worker(PROOF_FAULT="exit_after:evidence_items")
    customer = house.person(CUSTOMERS[0])
    file = ("invoice.pdf", small_pdf(), "application/pdf")
    sent = customer.send(f"/complaints/{complaint}/files", file=file)["id"]

    content = f"/files/{sent}/content"
    house.until_done(lambda: customer.until_answered(content).status_code == 200, "it is scanned")
    assert house.fault_has_fired()


@pytest.mark.parametrize("table", ["evidence_items", "complaints", "outbox_events"])
def test_a_worker_dies_while_it_deletes_old_data(house: House, table: str) -> None:
    house.everything()
    way = Way(house, 0)
    way.whole()
    house.wait(lambda: not _pending(house), "nothing waits")
    # Its worker has a row in every table that the deletion looks at.
    house.kill("dispatcher")
    house.kill("worker")
    house.time_passes(hours=25 * 31 * 24)
    house.sql(
        "INSERT INTO retention_switch (name, is_on, looked_at) VALUES ('by_age', true, now())"
    )
    house.worker(PROOF_FAULT=f"exit_after:{table}")
    client = build_celery(house.settings)
    (job,) = [one for one in REGULAR_JOBS if one.run is delete_old_data]

    client.send_task(job.name, queue=Queue.GENERAL.value)
    client.close()
    house.wait(house.fault_has_fired, "the worker has died")

    def deleted() -> bool:
        found = house.sql("SELECT content_deleted_at IS NOT NULL, description FROM complaints")
        return found == [(True, "")] and not house.sql("SELECT id FROM evidence_items")

    house.until_done(deleted, "the old data is deleted")
    assert not [one for one in house.settings.storage_folder.rglob("*") if one.is_file()]


def _pending(house: House) -> int:
    return house.number("SELECT count(*) FROM outbox_events WHERE status = 'pending'")
