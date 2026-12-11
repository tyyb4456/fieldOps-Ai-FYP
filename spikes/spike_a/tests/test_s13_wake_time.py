"""Scenario 13 — Wake time from decision commit to graph running. Information, not pass/fail."""

import json
import statistics

from spike import settings
from tests.conftest import ROOT, q, wait_until
from tests.flows import decide, start_and_wait

N = 20


def test_wake_time(stack):
    stack.worker()  # 2 workers
    samples = []
    for _ in range(N):
        c = start_and_wait()
        d = decide(c["complaint_id"], "approved")
        wait_until(lambda d=d: q("SELECT 1 FROM event_receipts WHERE event_id=%s", d["event_id"]), 30)
        row = q(
            """
            SELECT o.dispatched_at, t.started_at AS task_at,
                   (SELECT min(started_at) FROM node_runs n
                     WHERE n.workflow_id=%s AND n.node='load_decision') AS node_at
            FROM outbox o JOIN task_runs t ON t.event_id=o.event_id WHERE o.event_id=%s
            ORDER BY t.started_at LIMIT 1
            """,
            c["workflow_id"],
            d["event_id"],
        )[0]
        commit = d["committed_at"]
        samples.append(
            {
                "to_dispatch_ms": (row["dispatched_at"] - commit).total_seconds() * 1000,
                "to_task_ms": (row["task_at"] - commit).total_seconds() * 1000,
                "to_node_ms": (row["node_at"] - commit).total_seconds() * 1000,
            }
        )

    def stats(key):
        xs = sorted(s[key] for s in samples)
        return {
            "p50": round(statistics.median(xs)),
            "p95": round(xs[int(0.95 * (len(xs) - 1))]),
            "max": round(xs[-1]),
        }

    result = {
        "n": N,
        "dispatcher_poll_s": settings.DISPATCH_POLL_S,
        "commit_to_dispatched": stats("to_dispatch_ms"),
        "commit_to_task_start": stats("to_task_ms"),
        "commit_to_load_decision_node": stats("to_node_ms"),
    }
    print(json.dumps(result, indent=2))
    (ROOT / "results" / "wake_time.json").write_text(json.dumps(result, indent=2))
