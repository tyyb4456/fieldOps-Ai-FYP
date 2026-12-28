"""CSV imports of setup data: what can happen to one, and when (Doc 08 §13.1, ADR 0008)."""

from datetime import datetime
from enum import StrEnum

# Of one organization, unless the settings say otherwise.
IMPORTS_PER_HOUR = 20
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5_000


class ImportType(StrEnum):
    """In the order in which they are loaded: later files point to earlier ones."""

    SKILLS = "skills"
    REGIONS = "regions"
    ASSET_TYPES = "asset_types"
    TECHNICIANS = "technicians"
    CUSTOMERS = "customers"
    CONTACTS = "contacts"
    ASSETS = "assets"


class ImportStatus(StrEnum):
    UPLOADED = "uploaded"
    VALIDATING = "validating"
    VALIDATED = "validated"
    COMMITTING = "committing"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class RowAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    UNCHANGED = "unchanged"
    ERROR = "error"


class ImportAction(StrEnum):
    """What an admin can do with an import now."""

    COMMIT = "commit"
    CANCEL = "cancel"
    DOWNLOAD_ERRORS = "download_errors"


class ImportProblem(StrEnum):
    """Why an import failed as a whole."""

    # Whoever confirmed it is no longer an admin.
    NOT_AN_ADMIN = "not_an_admin"
    FILE_MISSING = "file_missing"
    # Several workers started it and none came forward.
    GAVE_UP = "gave_up"
    UNEXPECTED = "unexpected"


# What is shown when the file is deleted. The name of a file can be the one of a person.
FILE_NAME_GONE = "(deleted)"

BEING_CHECKED = frozenset({ImportStatus.UPLOADED, ImportStatus.VALIDATING})
# A worker has something to do.
AT_WORK = BEING_CHECKED | {ImportStatus.COMMITTING}
BEFORE_THE_APPLY = BEING_CHECKED | {ImportStatus.VALIDATED}


def import_state(
    status: ImportStatus, expires_at: datetime | None, *, now: datetime
) -> ImportStatus:
    """A checked import that nobody confirmed in time has expired, also before a task marks it."""
    if status is ImportStatus.VALIDATED and (expires_at is None or expires_at <= now):
        return ImportStatus.EXPIRED
    return status


def import_actions(
    state: ImportStatus, *, changes: int, errors: int, purged: bool
) -> tuple[ImportAction, ...]:
    """``changes`` is how many rows would create or update something."""
    actions = []
    if state is ImportStatus.VALIDATED and changes:
        actions.append(ImportAction.COMMIT)
    if state in BEFORE_THE_APPLY:
        actions.append(ImportAction.CANCEL)
    if errors and state not in AT_WORK and not purged:
        actions.append(ImportAction.DOWNLOAD_ERRORS)
    return tuple(actions)
