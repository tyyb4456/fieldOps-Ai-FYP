"""The cap on assignment reviews (Doc 06 §5.2, ADR 0011 decisions 11 and 12).

A work order may be rejected 3 times, counted since it was created or since its technician was
last released. The next review asks the admin to choose a technician by hand, and offers no
rejection, so the loop always ends.
"""

from dataclasses import dataclass

REJECTION_CAP = 3


@dataclass(frozen=True, slots=True)
class AssignmentAttempt:
    number: int
    manual_selection: bool


def next_attempt(rejections: int) -> AssignmentAttempt:
    """``rejections``: those of the work order since it was created or last released."""
    if rejections < 0:
        raise ValueError("rejections cannot be negative")
    return AssignmentAttempt(number=rejections + 1, manual_selection=rejections >= REJECTION_CAP)
