"""Fault points driven by the `faults` table, so tests can arm them across processes."""

from __future__ import annotations

import os
import sys
import time

from spike.db import tx


class InjectedFault(RuntimeError):
    pass


def arm(name: str, action: str, arg: float | None = None, times: int = 1) -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO faults (name, action, arg, remaining) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (name) DO UPDATE SET action=EXCLUDED.action, arg=EXCLUDED.arg, "
            "remaining=EXCLUDED.remaining",
            (name, action, arg, times),
        )


def point(name: str) -> None:
    """Fire the fault if armed. Consumption commits before the fault fires."""
    with tx() as c:
        row = c.execute(
            "UPDATE faults SET remaining = remaining - 1 WHERE name=%s AND remaining > 0 "
            "RETURNING action, arg",
            (name,),
        ).fetchone()
    if row is None:
        return
    action, arg = row["action"], row["arg"]
    if action == "exit":
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(17)  # hard kill: no finally blocks, no ack, no cleanup
    elif action == "sleep":
        time.sleep(arg or 1.0)
    elif action == "raise":
        raise InjectedFault(name)
