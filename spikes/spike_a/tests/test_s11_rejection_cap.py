"""Scenario 11 — Three assignment rejections lead to manual assignment; the counter survives restarts."""

from spike import executor
from tests.conftest import q, q1, wait_status, wait_until
from tests.flows import decide, start_and_wait, wait_assignment_review


def test_rejection_cap_survives_full_restarts(procs):
    procs.dispatcher()
    procs.worker()
    c = start_and_wait()
    d = decide(c["complaint_id"], "approved")

    for attempt in (1, 2, 3):
        wait_assignment_review(c["complaint_id"], "assignment", attempt)
        wait_status(c["workflow_id"], "waiting_for_human")
        # Full restart between every rejection: counter must come from the checkpoint.
        procs.kill_all()
        procs.dispatcher()
        procs.worker()
        d = decide(c["complaint_id"], "rejected", kind="assignment", reason=f"no #{attempt}")
        wait_until(lambda d=d: q("SELECT 1 FROM event_receipts WHERE event_id=%s", d["event_id"]), 30)

    wait_assignment_review(c["complaint_id"], "manual_assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")
    assert q1("SELECT count(*) FROM review_requests WHERE kind='assignment'") == 3  # no 4th auto attempt

    state = executor.graph().get_state({"configurable": {"thread_id": str(c["workflow_id"])}}).values
    assert state["assignment_attempts"] == 3
    assert state["assignment_kind"] == "manual_assignment"
    # Database agrees with the checkpoint.
    assert (
        q1(
            "SELECT count(*) FROM decisions d JOIN review_requests r ON r.id=d.review_request_id "
            "WHERE r.kind='assignment' AND d.decision='rejected'"
        )
        == 3
    )

    decide(c["complaint_id"], "approved", kind="manual_assignment")
    wait_status(c["workflow_id"], "completed")
