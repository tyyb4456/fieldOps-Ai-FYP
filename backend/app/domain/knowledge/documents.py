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
# Of all pieces of one document. The largest manual of the evaluation has 584.
MAX_CHUNKS = 5000
# Of one page. The longest one of the evaluation has 5,886.
MAX_PAGE_CHARACTERS = 30_000
# Of the column in the database. A model with another size needs a migration.
EMBEDDING_DIMENSIONS = 384


class DocType(StrEnum):
    MANUAL = "manual"
    PARTS = "parts"


class Audience(StrEnum):
    """Who may get answers from it. Customers only from what is marked for them."""

    TECHNICAL = "technical"
    CUSTOMER = "customer"


class VersionStatus(StrEnum):
    """Only the published version of a document can be found, and there is at most one."""

    # Nobody opens the file outside the checks.
    QUARANTINED = "quarantined"
    CHECKED = "checked"
    # For good. The file is deleted, and the reason stays.
    REJECTED = "rejected"
    PUBLISHED = "published"
    # A later one was published. It can be prepared and published again.
    SUPERSEDED = "superseded"
    # For good. The file stays until an admin deletes it.
    REVOKED = "revoked"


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


class JobKind(StrEnum):
    CHECK = "check"
    # Reads the text, cuts it and embeds it, so that the version can be published.
    PREPARE = "prepare"


class JobStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    # It came to an end. After a check, the version says with which result.
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobStage(StrEnum):
    VIRUS_SCAN = "virus_scan"
    READING = "reading"
    # Of a preparation.
    EXTRACTING = "extracting"
    EMBEDDING = "embedding"


FIRST_STAGES = {
    JobKind.CHECK: JobStage.VIRUS_SCAN,
    JobKind.PREPARE: JobStage.EXTRACTING,
}


class JobProblem(StrEnum):
    """Why a job did not work. After a check, nobody knows whether the file is good: it stays in
    quarantine and can be checked again."""

    SCANNER_UNAVAILABLE = "scanner_unavailable"
    SCAN_FAILED = "scan_failed"
    # Reading it took too long or needed too much memory.
    LIMIT_REACHED = "limit_reached"
    READING_FAILED = "reading_failed"
    # Several workers started it and none came forward.
    GAVE_UP = "gave_up"
    UNEXPECTED = "unexpected"
    # Of a preparation.
    EMBEDDER_UNAVAILABLE = "embedder_unavailable"
    FILE_MISSING = "file_missing"
    # On more than half of the pages.
    NO_TEXT = "no_text"
    TOO_MUCH_TEXT = "too_much_text"
    # The version was revoked, or its details changed and another job does it now.
    CANCELLED = "cancelled"


class VersionAction(StrEnum):
    CHECK_AGAIN = "check_again"
    PREPARE = "prepare"
    PUBLISH = "publish"
    REVOKE = "revoke"
    DELETE_FILE = "delete_file"


class PieceKind(StrEnum):
    TEXT = "text"
    TABLE = "table"
    PROCEDURE = "procedure"
    WARNING = "warning"
    DIAGRAM = "diagram"
    # A table of contents or an index. It names everything and explains nothing.
    CONTENTS = "contents"


class PageProblem(StrEnum):
    # It took too long, needed too much memory, or broke the program that reads it.
    NOT_READ = "not_read"
    NO_TEXT = "no_text"
    # A font without its table of letters: a person can read the page, and nobody can search it.
    UNREADABLE_SIGNS = "unreadable_signs"


class TextWarning(StrEnum):
    """What an admin has to confirm before publishing."""

    PAGES_NOT_READ = "pages_not_read"
    MANY_PAGES_WITHOUT_TEXT = "many_pages_without_text"
    UNREADABLE_SIGNS = "unreadable_signs"


OPEN_JOBS = frozenset({JobStatus.QUEUED, JobStatus.PROCESSING})


# What can be prepared, and then published.
_USABLE = frozenset({VersionStatus.CHECKED, VersionStatus.PUBLISHED, VersionStatus.SUPERSEDED})


def version_actions(
    status: VersionStatus, job: JobStatus, *, is_ready: bool = False, has_file: bool = True
) -> tuple[VersionAction, ...]:
    """``is_ready``: its text is cut and embedded. ``job``: the latest one."""
    if status is VersionStatus.QUARANTINED and job is JobStatus.FAILED:
        return (VersionAction.CHECK_AGAIN,)
    if status is VersionStatus.REVOKED and has_file:
        return (VersionAction.DELETE_FILE,)
    if status not in _USABLE:
        return ()
    found = []
    if job not in OPEN_JOBS:
        if is_ready and status is not VersionStatus.PUBLISHED:
            found.append(VersionAction.PUBLISH)
        found.append(VersionAction.PREPARE)
    return (*found, VersionAction.REVOKE)


# In the manuals of the evaluation, a page is either below 1% or above 16%.
_ODD_SHARE = 0.1
_LITTLE_TEXT = 40


def page_problem(text: str) -> PageProblem | None:
    if len(text.strip()) < _LITTLE_TEXT:
        return PageProblem.NO_TEXT
    odd = sum(not (sign.isprintable() or sign.isspace()) or sign == "\ufffd" for sign in text)
    return PageProblem.UNREADABLE_SIGNS if odd > _ODD_SHARE * len(text) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class TextQuality:
    """Numbers of pages, after the text was read."""

    pages: int
    not_read: int
    without_text: int
    unreadable: int

    @property
    def has_enough_text(self) -> bool:
        return (self.not_read + self.without_text) * 2 <= self.pages

    @property
    def warnings(self) -> tuple[TextWarning, ...]:
        found = {
            TextWarning.PAGES_NOT_READ: self.not_read > 0,
            # Every manual has a few, such as a cover or a page left empty.
            TextWarning.MANY_PAGES_WITHOUT_TEXT: self.without_text * 10 > self.pages,
            TextWarning.UNREADABLE_SIGNS: self.unreadable > 0,
        }
        return tuple(warning for warning, applies in found.items() if applies)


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
