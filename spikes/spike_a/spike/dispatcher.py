"""Outbox dispatcher: claim with a lease (SKIP LOCKED), publish, mark dispatched.

Run: python -m spike.dispatcher
"""

from __future__ import annotations

import os
import signal
import socket
import time
import uuid
from typing import Any

from spike import faults, settings
from spike.celery_app import app
from spike.db import tx

OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
_running = True


def claim(batch: int = 20) -> list[dict[str, Any]]:
    with tx() as c:
        return c.execute(
            """
            UPDATE outbox SET claimed_by=%s,
                   claimed_until = clock_timestamp() + make_interval(secs => %s),
                   attempt_count = attempt_count + 1
            WHERE event_id IN (
                SELECT event_id FROM outbox
                WHERE status='pending' AND available_at <= clock_timestamp()
                  AND (claimed_until IS NULL OR claimed_until < clock_timestamp())
                ORDER BY created_at LIMIT %s
                FOR UPDATE SKIP LOCKED)
            RETURNING event_id, payload, attempt_count
            """,
            (OWNER, settings.DISPATCH_CLAIM_S, batch),
        ).fetchall()


def publish(payload: dict[str, Any]) -> None:
    # retry=False: fail fast when the broker is down; the outbox row is the retry.
    app.send_task(
        "workflow.handle_event",
        args=[payload],
        queue="workflow",
        task_id=payload["event_id"],
        retry=False,
    )


def dispatch_once() -> int:
    rows = claim()
    for row in rows:
        try:
            publish(row["payload"])
        except Exception as exc:  # noqa: BLE001 - broker errors are many types; all are "try later"
            backoff = min(10.0, 0.5 * 2 ** (row["attempt_count"] - 1))
            with tx() as c:
                c.execute(
                    "UPDATE outbox SET claimed_by=NULL, claimed_until=NULL, last_error=%s, "
                    "available_at = clock_timestamp() + make_interval(secs => %s) "
                    "WHERE event_id=%s",
                    (f"{type(exc).__name__}: {exc}"[:500], backoff, row["event_id"]),
                )
            continue
        faults.point("dispatcher_after_publish")
        with tx() as c:
            c.execute(
                "UPDATE outbox SET status='dispatched', dispatched_at=clock_timestamp() "
                "WHERE event_id=%s AND claimed_by=%s",
                (row["event_id"], OWNER),
            )
    return len(rows)


def restore_unacked() -> None:
    """Return messages held by dead workers (older than visibility_timeout) to the queue.

    Celery workers do this themselves only when they run the async event loop (Linux).
    On Windows (synloop) the restore never runs while the queue is idle, so the
    dispatcher does it. kombu takes a Redis mutex, so several dispatchers are safe.
    """
    with app.connection_for_write() as conn:
        conn.default_channel.qos.restore_visible(num=100, interval=1)


def main() -> None:
    def stop(*_: Any) -> None:
        global _running
        _running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(f"dispatcher {OWNER} up", flush=True)
    last_restore = 0.0
    while _running:
        if time.monotonic() - last_restore > 1.0:
            last_restore = time.monotonic()
            try:
                restore_unacked()
            except Exception as exc:  # noqa: BLE001 - broker down: the outbox path handles that
                print(f"restore error: {exc!r}", flush=True)
        try:
            n = dispatch_once()
        except Exception as exc:  # noqa: BLE001 - DB blip: keep looping
            print(f"dispatch error: {exc!r}", flush=True)
            n = 0
        if n == 0:
            time.sleep(settings.DISPATCH_POLL_S)


if __name__ == "__main__":
    main()
