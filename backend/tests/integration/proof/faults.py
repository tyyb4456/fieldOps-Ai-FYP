"""What the proof's processes and its tests both know about the faults that a test arms."""

import os
import re
from pathlib import Path
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

WORKER_EXIT_CODE = 70
DISPATCHER_EXIT_CODE = 71
# How long ``pause_after_work_order`` holds the node after the work order's commit.
PAUSE_SECONDS = 5


def fire_once() -> bool:
    """True the first time in all processes of one test (``PROOF_FAULT_MARKER``)."""
    marker = Path(os.environ["PROOF_FAULT_MARKER"])
    try:
        marker.touch(exist_ok=False)
    except FileExistsError:
        return False
    return True


def exit_after_saving(factory: sessionmaker[Session], fault: str, exit_code: int) -> None:
    """``fault`` is ``exit_after:<table>``: the program ends without a word right after the
    transaction that changed something there, and before anybody heard of it. Only once."""
    kind, _, table = fault.partition(":")
    if kind != "exit_after":
        return
    changes = re.compile(rf"\s*(INSERT INTO|UPDATE|DELETE FROM) {table}\b")

    @event.listens_for(factory.kw["bind"], "after_cursor_execute")
    def _note(connection: Any, _: Any, statement: str, *__: Any) -> None:
        if changes.match(statement):
            connection.info["changed"] = True

    @event.listens_for(factory, "before_commit")
    def _remember(session: Session) -> None:
        session.flush()
        session.info["changed"] = session.connection().info.pop("changed", False)

    @event.listens_for(factory, "after_commit")
    def _exit(session: Session) -> None:
        if session.info.pop("changed", False) and fire_once():
            os._exit(exit_code)
