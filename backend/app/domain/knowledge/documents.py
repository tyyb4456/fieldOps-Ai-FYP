"""Documents of the knowledge base: what one can be, and what happens to its file
(Doc 07 §5, ADR 0014)."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_PAGES = 500
# Of one organization, unless the settings say otherwise.
UPLOADS_PER_HOUR = 20
MAX_EQUIPMENT = 50


class DocType(StrEnum):
    MANUAL = "manual"
    PARTS = "parts"


class Audience(StrEnum):
    """Who may get answers from it. Customers only from what is marked for them."""

    TECHNICAL = "technical"
    CUSTOMER = "customer"


class VersionStatus(StrEnum):
    """Nothing here can be searched. Publishing follows in Part C."""

    # Nobody opens the file outside the checks.
    QUARANTINED = "quarantined"
    CHECKED = "checked"
    # For good. The file is deleted, and the reason stays.
    REJECTED = "rejected"


class Refusal(StrEnum):
    """What is wrong with the file itself. Checking it again would not help."""

    VIRUS = "virus"
    # A virus protection on the server can take a file away before it is checked.
    FILE_MISSING = "file_missing"
    UNREADABLE = "unreadable"
    PASSWORD = "password"  # noqa: S105 - a reason, not a secret
    TOO_MANY_PAGES = "too_many_pages"
    # A scan without text.
    NO_TEXT = "no_text"


class JobStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    # The check came to an end. The version says with which result.
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobStage(StrEnum):
    VIRUS_SCAN = "virus_scan"
    READING = "reading"


class JobProblem(StrEnum):
    """Why nobody knows whether the file is good. It stays in quarantine and can be checked
    again."""

    SCANNER_UNAVAILABLE = "scanner_unavailable"
    SCAN_FAILED = "scan_failed"
    # Reading it took too long or needed too much memory.
    LIMIT_REACHED = "limit_reached"
    READING_FAILED = "reading_failed"
    # Several workers started it and none came forward.
    GAVE_UP = "gave_up"
    UNEXPECTED = "unexpected"


class VersionAction(StrEnum):
    CHECK_AGAIN = "check_again"


OPEN_JOBS = frozenset({JobStatus.QUEUED, JobStatus.PROCESSING})


def version_actions(status: VersionStatus, job: JobStatus) -> tuple[VersionAction, ...]:
    if status is VersionStatus.QUARANTINED and job is JobStatus.FAILED:
        return (VersionAction.CHECK_AGAIN,)
    return ()


@dataclass(frozen=True, slots=True)
class Equipment:
    """What a document is about. There is no catalog of models, so both are text."""

    manufacturer: str
    model: str


def each_once(equipment: Iterable[Equipment]) -> tuple[Equipment, ...]:
    """Without repetitions, whatever the case of the letters. The first one stays."""
    found: dict[tuple[str, str], Equipment] = {}
    for one in equipment:
        found.setdefault((one.manufacturer.casefold(), one.model.casefold()), one)
    return tuple(found.values())
