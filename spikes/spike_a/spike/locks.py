"""Two candidate execution locks for one workflow (Doc 06 §13, Doc 08 §10.2)."""

from __future__ import annotations

import os
import socket
import threading
import uuid
from typing import Protocol

import psycopg

from spike import settings
from spike.db import tx


class LockBusy(Exception):
    pass


class WorkflowLock(Protocol):
    def acquire(self) -> bool: ...
    def release(self) -> None: ...
    @property
    def lost(self) -> bool: ...


class LeaseLock:
    """Row in workflow_leases with a TTL, a heartbeat, and a fencing token."""

    def __init__(self, workflow_id: str, ttl_s: float | None = None) -> None:
        self.workflow_id = workflow_id
        self.ttl = ttl_s or settings.LEASE_TTL_S
        self.owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.token: int | None = None
        self._stop = threading.Event()
        self._lost = False
        self._hb: threading.Thread | None = None

    def acquire(self) -> bool:
        with tx() as c:
            row = c.execute(
                "INSERT INTO workflow_leases (workflow_id, owner, lease_until) "
                "VALUES (%s, %s, clock_timestamp() + make_interval(secs => %s)) "
                "ON CONFLICT (workflow_id) DO UPDATE SET owner = EXCLUDED.owner, "
                "  token = workflow_leases.token + 1, lease_until = EXCLUDED.lease_until "
                "WHERE workflow_leases.lease_until < clock_timestamp() "
                "RETURNING token",
                (self.workflow_id, self.owner, self.ttl),
            ).fetchone()
        if row is None:
            return False
        self.token = row["token"]
        self._hb = threading.Thread(target=self._heartbeat, daemon=True)
        self._hb.start()
        return True

    def _heartbeat(self) -> None:
        while not self._stop.wait(self.ttl / 3):
            try:
                with tx() as c:
                    n = c.execute(
                        "UPDATE workflow_leases SET lease_until = clock_timestamp() + "
                        "make_interval(secs => %s) WHERE workflow_id=%s AND owner=%s",
                        (self.ttl, self.workflow_id, self.owner),
                    ).rowcount
                if n == 0:
                    self._lost = True
                    return
            except psycopg.Error:
                pass  # keep trying until the lease would have expired anyway

    @property
    def lost(self) -> bool:
        return self._lost

    def release(self) -> None:
        self._stop.set()
        if self._hb:
            self._hb.join(timeout=2)
        with tx() as c:
            c.execute(
                "UPDATE workflow_leases SET lease_until = clock_timestamp() - interval '1 second' "
                "WHERE workflow_id=%s AND owner=%s",
                (self.workflow_id, self.owner),
            )


class AdvisoryLock:
    """Session-level advisory lock on a dedicated connection (not from the pool)."""

    def __init__(self, workflow_id: str) -> None:
        self.workflow_id = workflow_id
        self.conn: psycopg.Connection | None = None

    def acquire(self) -> bool:
        self.conn = psycopg.connect(
            settings.DOMAIN_DSN,
            autocommit=True,
            # Detect a dead peer instead of holding the lock for the OS TCP timeout.
            keepalives=1,
            keepalives_idle=5,
            keepalives_interval=2,
            keepalives_count=3,
        )
        got = self.conn.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (self.workflow_id,)
        ).fetchone()[0]
        if not got:
            self.conn.close()
            self.conn = None
        return bool(got)

    @property
    def lost(self) -> bool:
        return self.conn is None or self.conn.closed or self.conn.broken

    def release(self) -> None:
        if self.conn is None:
            return
        try:
            self.conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (self.workflow_id,))
        finally:
            self.conn.close()
            self.conn = None


class NoLock:
    """Control: no coordination at all."""

    def __init__(self, workflow_id: str) -> None:
        pass

    def acquire(self) -> bool:
        return True

    @property
    def lost(self) -> bool:
        return False

    def release(self) -> None:
        pass


def make_lock(workflow_id: str, kind: str | None = None) -> WorkflowLock:
    kind = kind or settings.LOCK_KIND
    return {"lease": LeaseLock, "advisory": AdvisoryLock, "none": NoLock}[kind](workflow_id)
