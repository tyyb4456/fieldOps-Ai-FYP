"""Scenario 6 — Redis down at commit time: outbox row stays pending, is sent after Redis returns."""

import os
import subprocess
import time

import pytest

from tests.conftest import q, q1, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait, wait_assignment_review


def test_broker_outage_during_commit(procs, proxy_factory):
    redis_proxy = proxy_factory("localhost", 6379)  # NOT 127.0.0.1: a native Redis 3.2 owns that here
    via_proxy = {"SPIKE_BROKER_URL": f"redis://127.0.0.1:{redis_proxy.port}/15"}
    procs.dispatcher(via_proxy)  # dispatcher reaches Redis only through the proxy
    procs.worker()
    c = start_and_wait()

    redis_proxy.cut()
    t0 = time.monotonic()
    d = decide(c["complaint_id"], "approved")  # the API transaction does not touch Redis
    commit_s = time.monotonic() - t0
    assert commit_s < 1.0

    wait_until(
        lambda: q1("SELECT attempt_count FROM outbox WHERE event_id=%s", d["event_id"]) >= 2,
        30,
        "dispatcher retried while Redis down",
    )
    row = q("SELECT * FROM outbox WHERE event_id=%s", d["event_id"])[0]
    assert row["status"] == "pending" and row["last_error"]
    print("last_error while down:", row["last_error"])
    time.sleep(1)
    assert len(effects("work_order")) == 0  # nothing advanced

    redis_proxy.restore()
    wait_until(lambda: q1("SELECT status FROM outbox WHERE event_id=%s", d["event_id"]) == "dispatched", 40)
    wait_assignment_review(c["complaint_id"], "assignment", 1)
    wait_status(c["workflow_id"], "waiting_for_human")
    assert len(effects("work_order")) == 1


@pytest.mark.skipif(os.environ.get("SPIKE_DOCKER") != "1", reason="restarts the shared Redis container")
def test_real_redis_restart_while_waiting(stack):
    c = start_and_wait()
    subprocess.run(["docker", "restart", "fieldops-redis-1"], check=True, capture_output=True)
    decide(c["complaint_id"], "approved")
    wait_assignment_review(c["complaint_id"], "assignment", 1, timeout=60)
    wait_status(c["workflow_id"], "waiting_for_human", timeout=60)
    assert len(effects("work_order")) == 1
