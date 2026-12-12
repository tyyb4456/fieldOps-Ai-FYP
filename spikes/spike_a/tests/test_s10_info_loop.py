"""Scenario 10 — Request changes → customer answers → new review version → approve. Full stack."""

from spike import usecases as uc
from tests.conftest import q, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait, wait_assignment_review


def test_information_request_loop(stack):
    c = start_and_wait()
    d = decide(c["complaint_id"], "changes_requested", reason="which unit?")
    wait_until(lambda: q("SELECT 1 FROM event_receipts WHERE event_id=%s", d["event_id"]), 30)
    wait_status(c["workflow_id"], "waiting_for_human")

    uc.answer_information_request(d["info_request_id"], "unit 4B")
    wait_until(
        lambda: q("SELECT 1 FROM review_requests WHERE complaint_id=%s AND version=2", c["complaint_id"]),
        30,
        "review v2",
    )
    wait_status(c["workflow_id"], "waiting_for_human")
    reviews = q("SELECT version, status FROM review_requests WHERE kind='complaint' ORDER BY version")
    assert [(r["version"], r["status"]) for r in reviews] == [(1, "decided"), (2, "open")]

    decide(c["complaint_id"], "approved")
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    assert len(effects("work_order")) == 1


def test_two_rounds_of_changes(stack):
    c = start_and_wait()
    for round_ in (1, 2):
        d = decide(c["complaint_id"], "changes_requested", reason=f"round {round_}")
        wait_until(lambda d=d: q("SELECT 1 FROM event_receipts WHERE event_id=%s", d["event_id"]), 30)
        uc.answer_information_request(d["info_request_id"], f"answer {round_}")
        wait_until(
            lambda r=round_: q(
                "SELECT 1 FROM review_requests WHERE complaint_id=%s AND version=%s", c["complaint_id"], r + 1
            ),
            30,
        )
    wait_status(c["workflow_id"], "waiting_for_human")
    decide(c["complaint_id"], "rejected")
    wait_status(c["workflow_id"], "completed")
    assert effects("work_order") == []
    assert len(effects("notification")) == 1
