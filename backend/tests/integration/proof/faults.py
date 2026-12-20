"""What the proof's processes and its tests both know about the faults that a test arms."""

import os
from pathlib import Path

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
