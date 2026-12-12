"""Fake application use cases. Each is one short transaction; business row + outbox row commit together."""

from __future__ import annotations

import os
import uuid
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb

from spike.db import tx


class StaleDecision(Exception):
    """Decision is for a review that is no longer open or no longer the current version."""


class NotOpen(Exception):
    pass


def _outbox(c: Any, event_type: str, workflow_id: uuid.UUID, wake_key: str, **extra: Any) -> uuid.UUID:
    event_id = uuid.uuid4()
    payload = {
        "schema_version": 1,
        "event_id": str(event_id),
        "workflow_id": str(workflow_id),
        "wake_key": wake_key,
        **extra,
    }
    c.execute(
        "INSERT INTO outbox (event_id, event_type, aggregate_id, payload) VALUES (%s,%s,%s,%s)",
        (event_id, event_type, workflow_id, Jsonb(payload)),
    )
    return event_id


# ---------------------------------------------------------------- commands (API side)


def create_complaint() -> dict[str, uuid.UUID]:
    """CreateComplaint: complaint + workflow row + review v1 + ComplaintCreated, one transaction."""
    complaint_id, workflow_id, review_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with tx() as c:
        c.execute("INSERT INTO complaints (id) VALUES (%s)", (complaint_id,))
        c.execute("INSERT INTO workflows (id, complaint_id) VALUES (%s,%s)", (workflow_id, complaint_id))
        c.execute(
            "INSERT INTO review_requests (id, complaint_id, kind, version) VALUES (%s,%s,'complaint',1)",
            (review_id, complaint_id),
        )
        event_id = _outbox(c, "ComplaintCreated", workflow_id, "start", complaint_id=str(complaint_id))
    return {
        "complaint_id": complaint_id,
        "workflow_id": workflow_id,
        "review_id": review_id,
        "event_id": event_id,
    }


def decide_review(
    review_request_id: uuid.UUID,
    decision: str,
    *,
    expected_version: int,
    reason: str | None = None,
    fail_before_commit: bool = False,
) -> dict[str, Any]:
    """Approval use case: validate, persist decision, (maybe) info request, outbox — one transaction."""
    with tx() as c:
        rr = c.execute(
            "SELECT r.*, w.id AS workflow_id, cp.status AS complaint_status "
            "FROM review_requests r JOIN complaints cp ON cp.id = r.complaint_id "
            "JOIN workflows w ON w.complaint_id = r.complaint_id "
            "WHERE r.id=%s FOR UPDATE OF r",
            (review_request_id,),
        ).fetchone()
        if rr is None:
            raise NotOpen("unknown review")
        if rr["complaint_status"] == "cancelled":
            raise NotOpen("complaint cancelled")
        latest = c.execute(
            "SELECT max(version) AS v FROM review_requests WHERE complaint_id=%s AND kind=%s",
            (rr["complaint_id"], rr["kind"]),
        ).fetchone()["v"]
        if rr["status"] != "open" or rr["version"] != expected_version or latest != rr["version"]:
            raise StaleDecision(
                f"review {rr['kind']} v{rr['version']} status={rr['status']}, "
                f"expected v{expected_version}, latest v{latest}"
            )
        decision_id = uuid.uuid4()
        c.execute(
            "INSERT INTO decisions (id, review_request_id, decision, reason) VALUES (%s,%s,%s,%s)",
            (decision_id, review_request_id, decision, reason),
        )
        c.execute("UPDATE review_requests SET status='decided' WHERE id=%s", (review_request_id,))
        info_id = None
        if decision == "changes_requested":
            # Doc 06 §6.4: the decision use case (not a node) creates the info request.
            info_id = uuid.uuid4()
            c.execute(
                "INSERT INTO information_requests (id, complaint_id, review_request_id, prompt) "
                "VALUES (%s,%s,%s,%s)",
                (info_id, rr["complaint_id"], review_request_id, reason or "please add details"),
            )
        event_id = _outbox(c, "ReviewDecided", rr["workflow_id"], f"review:{review_request_id}")
        committed_at: datetime = c.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
        if fail_before_commit:
            raise RuntimeError("injected failure inside decision transaction")
    return {
        "decision_id": decision_id,
        "event_id": event_id,
        "info_request_id": info_id,
        "committed_at": committed_at,
    }


def answer_information_request(info_request_id: uuid.UUID, response: str) -> uuid.UUID:
    with tx() as c:
        row = c.execute(
            "SELECT i.*, w.id AS workflow_id FROM information_requests i "
            "JOIN workflows w ON w.complaint_id = i.complaint_id WHERE i.id=%s FOR UPDATE OF i",
            (info_request_id,),
        ).fetchone()
        if row is None or row["status"] != "open":
            raise NotOpen("information request not open")
        c.execute(
            "UPDATE information_requests SET status='answered', response=%s, "
            "answered_at=clock_timestamp() WHERE id=%s",
            (response, info_request_id),
        )
        return _outbox(c, "InformationRequestAnswered", row["workflow_id"], f"info:{info_request_id}")


# ---------------------------------------------------------------- idempotent use cases (graph side)


def record_effect(c: Any, key: str, kind: str) -> None:
    c.execute(
        "INSERT INTO effects (key, kind) VALUES (%s,%s) "
        "ON CONFLICT (key) DO UPDATE SET attempts = effects.attempts + 1",
        (key, kind),
    )


def get_or_create_review(complaint_id: str, kind: str, version: int) -> dict[str, Any]:
    with tx() as c:
        c.execute(
            "INSERT INTO review_requests (id, complaint_id, kind, version) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (complaint_id, kind, version) DO NOTHING",
            (uuid.uuid4(), complaint_id, kind, version),
        )
        # A newer version supersedes any older open one of the same kind.
        c.execute(
            "UPDATE review_requests SET status='superseded' "
            "WHERE complaint_id=%s AND kind=%s AND version < %s AND status='open'",
            (complaint_id, kind, version),
        )
        return c.execute(
            "SELECT * FROM review_requests WHERE complaint_id=%s AND kind=%s AND version=%s",
            (complaint_id, kind, version),
        ).fetchone()


def save_review_summary(review_request_id: str, summary: str) -> None:
    """First writer wins; a re-run never overwrites."""
    with tx() as c:
        c.execute(
            "UPDATE review_requests SET summary=%s WHERE id=%s AND summary IS NULL",
            (summary, review_request_id),
        )


def create_work_order(complaint_id: str) -> str:
    with tx() as c:
        c.execute(
            "INSERT INTO work_orders (id, complaint_id) VALUES (%s,%s) ON CONFLICT (complaint_id) DO NOTHING",
            (uuid.uuid4(), complaint_id),
        )
        record_effect(c, f"work_order:{complaint_id}", "work_order")
        row = c.execute("SELECT id FROM work_orders WHERE complaint_id=%s", (complaint_id,)).fetchone()
        return str(row["id"])


def notify_outcome(complaint_id: str, review_request_id: str) -> None:
    with tx() as c:
        record_effect(c, f"notify:{review_request_id}", "notification")
        c.execute("UPDATE complaints SET status='rejected' WHERE id=%s", (complaint_id,))


def log_node(workflow_id: str, node: str) -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO node_runs (workflow_id, node, pid) VALUES (%s,%s,%s)",
            (workflow_id, node, os.getpid()),
        )


def load_decision(review_request_id: str) -> dict[str, Any] | None:
    with tx() as c:
        return c.execute(
            "SELECT d.*, r.complaint_id, r.kind, r.version FROM decisions d "
            "JOIN review_requests r ON r.id = d.review_request_id WHERE d.review_request_id=%s",
            (review_request_id,),
        ).fetchone()


def load_information_request(info_request_id: str) -> dict[str, Any] | None:
    with tx() as c:
        return c.execute("SELECT * FROM information_requests WHERE id=%s", (info_request_id,)).fetchone()


def information_request_for_review(review_request_id: str) -> dict[str, Any] | None:
    with tx() as c:
        return c.execute(
            "SELECT * FROM information_requests WHERE review_request_id=%s", (review_request_id,)
        ).fetchone()
