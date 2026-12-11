"""Scenario 5 — Worker killed mid-node: redelivery continues from the last checkpoint, no duplicate effect."""

import json
import subprocess
import sys
import time

import pytest

from spike import faults, locks, settings
from spike import usecases as uc
from tests.conftest import ROOT, broker_backlog, node_count, q, q1, receipts_for, wait_status, wait_until
from tests.flows import decide, effects, start_and_wait


@pytest.mark.parametrize("lock_kind", ["lease", "advisory"])
def test_killed_after_side_effect_before_checkpoint(procs, lock_kind):
    env = {"SPIKE_LOCK": lock_kind}
    procs.dispatcher(env)
    w1 = procs.worker(env)
    c = start_and_wait()

    faults.arm("after_work_order", "exit")
    d = decide(c["complaint_id"], "approved")
    w1.wait(timeout=30)  # the worker hard-exits right after committing the work order
    killed_at = time.monotonic()
    assert w1.returncode != 0
    assert len(effects("work_order")) == 1
    assert broker_unacked() == 1  # message still owned by the dead worker

    procs.worker(env)  # replacement worker
    wait_until(lambda: q("SELECT 1 FROM event_receipts WHERE event_id=%s", d["event_id"]), 60, "receipt")
    wait_status(c["workflow_id"], "waiting_for_human")
    recovered_after = time.monotonic() - killed_at

    # The node re-ran (from the checkpoint after load_decision); the use case made it a no-op.
    assert node_count(c["workflow_id"], "create_work_order") == 2
    assert node_count(c["workflow_id"], "load_decision") == 1
    [wo] = effects("work_order")
    assert wo["attempts"] == 2
    assert len(q("SELECT * FROM work_orders")) == 1
    assert "recovered" in receipts_for(c["workflow_id"])

    _record(lock_kind, recovered_after)


def broker_unacked() -> int:
    return broker_backlog()["unacked"]


def _record(lock_kind: str, seconds: float) -> None:
    p = ROOT / "results" / "worker_kill_recovery.json"
    data = json.loads(p.read_text()) if p.exists() else {}
    data.setdefault(lock_kind, []).append(round(seconds, 2))
    p.write_text(json.dumps(data, indent=2))


def test_lock_takeover_after_holder_killed():
    """Informational: how fast each lock frees after the process holding it dies."""
    wf = str(uc.create_complaint()["workflow_id"])
    timings = {}
    for kind in ("lease", "advisory"):
        code = (
            "import time;from spike.locks import make_lock;"
            f"l=make_lock('{wf}','{kind}');assert l.acquire();print('held',flush=True);"
            "time.sleep(60)"
        )
        p = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE)
        assert p.stdout is not None and p.stdout.readline().strip() == b"held"
        p.kill()
        p.wait()
        t0 = time.monotonic()
        lk = locks.make_lock(wf, kind)
        wait_until(lk.acquire, 30, f"{kind} takeover")
        timings[kind] = round(time.monotonic() - t0, 2)
        lk.release()
    print("takeover after holder killed:", timings, "lease ttl", settings.LEASE_TTL_S)
    assert timings["advisory"] < 2.0
    assert timings["lease"] <= settings.LEASE_TTL_S + 1
    (ROOT / "results" / "lock_takeover.json").write_text(json.dumps(timings, indent=2))


def test_task_runs_left_running_by_dead_worker_are_visible(procs):
    """The dead worker's task_runs row stays 'running': operators need a stale-run sweep."""
    procs.dispatcher()
    w = procs.worker()
    c = start_and_wait()
    faults.arm("after_work_order", "exit")
    decide(c["complaint_id"], "approved")
    w.wait(timeout=30)
    assert q1("SELECT count(*) FROM task_runs WHERE status='running'") == 1
