"""Celery app and the one workflow task."""

from __future__ import annotations

import os
import random
from typing import Any

import psycopg
from celery import Celery
from psycopg_pool import PoolTimeout

from spike import executor, settings
from spike.db import tx
from spike.locks import LockBusy

app = Celery("spike_a", broker=settings.BROKER_URL)
app.conf.update(
    task_default_queue="workflow",
    task_ignore_result=True,
    # Ack after the task body returns; a dead worker leaves the message unacked → redelivery.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={
        "visibility_timeout": settings.VISIBILITY_TIMEOUT_S,
        # kombu default scans `unacked` only every 10 s x 10 calls = ~100 s; a dead worker's
        # message would sit there that long after its visibility timeout expired.
        "unacked_restore_interval": 1,
        "unacked_restore_throttle": 1,
    },
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=2,
    worker_hijack_root_logger=False,
)

TRANSIENT = (psycopg.OperationalError, PoolTimeout, LockBusy)


def _task_run(task_id: str, event_id: str) -> int:
    with tx() as c:
        return c.execute(
            "INSERT INTO task_runs (task_id, event_id, pid) VALUES (%s,%s,%s) RETURNING id",
            (task_id, event_id, os.getpid()),
        ).fetchone()["id"]


def _task_done(run_id: int, status: str, detail: str) -> None:
    try:
        with tx() as c:
            c.execute(
                "UPDATE task_runs SET status=%s, detail=%s, finished_at=clock_timestamp() WHERE id=%s",
                (status, detail[:500], run_id),
            )
    except psycopg.Error:
        pass


@app.task(bind=True, name="workflow.handle_event", max_retries=30)
def handle_event(self: Any, envelope: dict[str, Any]) -> str:
    run_id = _task_run(self.request.id, envelope["event_id"])
    try:
        outcome = executor.handle_event(envelope)
    except TRANSIENT as exc:
        # Exponential backoff with jitter, capped small for the spike.
        delay = min(5.0, 0.3 * 2**self.request.retries) * (0.5 + random.random())
        _task_done(run_id, "retry", f"{type(exc).__name__}: {exc}")
        executor.reset_graph()  # rebuild against a fresh pool state
        raise self.retry(exc=exc, countdown=delay) from exc
    except Exception as exc:
        _task_done(run_id, "failed", f"{type(exc).__name__}: {exc}")
        raise
    _task_done(run_id, "done", outcome)
    return outcome
