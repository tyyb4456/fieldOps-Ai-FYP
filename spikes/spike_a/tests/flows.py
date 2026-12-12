"""Shared steps used by many scenarios."""

from __future__ import annotations

from typing import Any

from spike import usecases as uc
from tests.conftest import q, q1, wait_status, wait_until


def start_and_wait() -> dict[str, Any]:
    c = uc.create_complaint()
    wait_status(c["workflow_id"], "waiting_for_human")
    return c


def current_review(complaint_id: Any, kind: str = "complaint") -> dict[str, Any]:
    rows = q(
        "SELECT * FROM review_requests WHERE complaint_id=%s AND kind=%s ORDER BY version DESC LIMIT 1",
        complaint_id,
        kind,
    )
    return rows[0]


def decide(complaint_id: Any, decision: str, kind: str = "complaint", **kw: Any) -> dict[str, Any]:
    rr = current_review(complaint_id, kind)
    return uc.decide_review(rr["id"], decision, expected_version=rr["version"], **kw)


def wait_assignment_review(complaint_id: Any, kind: str, version: int, timeout: float = 30) -> None:
    wait_until(
        lambda: q1(
            "SELECT count(*) FROM review_requests WHERE complaint_id=%s AND kind=%s AND version=%s",
            complaint_id,
            kind,
            version,
        ),
        timeout,
        f"{kind} v{version}",
    )


def effects(kind: str | None = None) -> list[dict[str, Any]]:
    if kind:
        return q("SELECT * FROM effects WHERE kind=%s", kind)
    return q("SELECT * FROM effects")
